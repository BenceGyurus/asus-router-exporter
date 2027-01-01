import base64
import http.cookiejar
import json
import unittest
import urllib.error
import urllib.parse

from asus_exporter import Exporter, RouterClient, RouterError, parse_wireless


class FakeResponse:
    def __init__(self, url, body):
        self.url, self.body = url, body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def geturl(self):
        return self.url

    def read(self, _):
        return self.body.encode()


class FakeOpener:
    def __init__(self, client):
        self.client, self.logins, self.paths = client, 0, []
        self.ticks, self.used = 100, 30
        self.responses = {}

    def open(self, request, timeout):
        url = request.full_url
        path = urllib.parse.urlsplit(url).path
        if path == '/login.cgi':
            self.logins += 1
            if request.get_header('Referer') != 'http://router.test/Main_Login.asp' or request.get_header('Origin') != 'http://router.test':
                raise AssertionError('Login must send browser-style origin and referer')
            fields = urllib.parse.parse_qs(request.data.decode())
            if fields.get('next_page') != ['index.asp']:
                raise AssertionError('Login must select the router home page')
            if fields.get('login_authorization') == [base64.b64encode(b'example-user:unit-test-password').decode()]:
                self.client.cookies.set_cookie(http.cookiejar.Cookie(0, 'asus_token', 'test', None, False, 'router.test', False, False, '/', True, False, None, False, None, None, {}, False))
            return FakeResponse(url, '')
        self.paths.append(path)
        if request.get_header('Referer') != 'http://router.test/index.asp':
            raise AssertionError('Authenticated reads must include a router referer')
        data = {
            '/ajax_status.xml': '<devicemap><sys>uptimeStr=clock(123 secs since boot)</sys><wan>wlan0_radio_flag=1</wan></devicemap>',
            '/cpu_ram_status.asp': 'var cpuInfo, memInfo = new Object(); cpuInfo = {"cpu0":{"total":"%d","usage":"%d"}}; memInfo = {"total":"128","used":"70","free":"58"};' % (self.ticks, self.used),
            '/ajax_ethernet_ports.asp': 'get_wan_lan_status = {"portSpeed":{"WAN 0":"M","LAN 1":"X"},"portCount":{"wanCount":1,"lanCount":1}};',
            '/appGet.cgi': json.dumps({'get_clientlist': {'AA:BB:CC:DD:EE:FF': {'isOnline': '1'}, 'maclist': ['AA:BB:CC:DD:EE:FF']}}),
            '/Main_WStatus_Content.asp': '<textarea id="wl_log">OP Mode : AP\nChannel : 36\nStations List\nidx MAC PhyMode TX_RATE RX_RATE\nMain AA:BB:CC:DD:EE:FF 11AC 866M 526M 00:33:35\n</textarea>',
        }
        data.update(self.responses)
        if data.get(path) is None:
            raise urllib.error.HTTPError(url, 404, 'Not Found', {}, None)
        return FakeResponse(url, data[path])


class ExporterTests(unittest.TestCase):
    def setUp(self):
        self.client = RouterClient('http://router.test', 'example-user', 'unit-test-password', 2)
        self.fake = FakeOpener(self.client)
        self.client.opener = self.fake

    def test_login_scrape_and_cpu_delta(self):
        exporter = Exporter(self.client)
        first = exporter.scrape()
        self.assertIn('asus_router_up 1', first)
        self.assertIn('asus_router_uptime_seconds 123', first)
        self.assertIn('asus_router_memory_bytes{state="total"} 131072', first)
        self.assertIn('asus_router_ethernet_link_speed_bits_per_second{port="WAN 0"} 100000000', first)
        self.assertIn('asus_router_wireless_stations{radio="0"} 1', first)
        self.assertNotIn('AA:BB:CC:DD:EE:FF', first)
        self.assertNotIn('asus_router_cpu_utilization_ratio', first)
        self.fake.ticks, self.fake.used = 200, 55
        second = exporter.scrape()
        self.assertIn('asus_router_cpu_utilization_ratio{core="cpu0"} 0.25', second)
        self.assertEqual(self.fake.logins, 1)
        self.assertEqual(self.fake.paths.count('/update.cgi'), 1)

    def test_missing_hardware_endpoints_do_not_select_legacy_mode(self):
        exporter = Exporter(self.client)
        self.fake.responses.update({'/cpu_ram_status.asp': None, '/ajax_ethernet_ports.asp': None})
        failed = exporter.scrape()
        self.assertIn('asus_router_collector_success{collector="hardware"} 0', failed)
        self.assertIn('asus_router_collector_success{collector="ethernet"} 0', failed)
        self.fake.responses.clear()
        recovered = exporter.scrape()
        self.assertIn('asus_router_up 1', recovered)
        self.assertIn('asus_router_ethernet_link_up{port="WAN 0"} 1', recovered)

    def test_ac53_xml_hardware_and_absent_ethernet(self):
        self.fake.responses.update({
            '/cpu_ram_status.asp': None,
            '/cpu_ram_status.xml': '''<info>
<cpu_info><cpu><total>100</total><usage>10</usage></cpu></cpu_info>
<mem_info><total>61888</total><free>30840</free><used>31048</used></mem_info>
</info>''',
            '/ajax_ethernet_ports.asp': None,
        })
        exporter = Exporter(self.client)
        first = exporter.scrape()
        self.assertIn('asus_router_memory_bytes{state="total"} 63373312', first)
        self.assertNotIn('asus_router_ethernet_link', first)
        self.assertNotIn('collector="ethernet"', first)
        self.assertIn('asus_router_up 1', first)
        self.fake.responses['/cpu_ram_status.xml'] = self.fake.responses['/cpu_ram_status.xml'].replace(
            '<total>100</total><usage>10', '<total>200</total><usage>40')
        second = exporter.scrape()
        self.assertIn('asus_router_cpu_utilization_ratio{core="cpu0"} 0.3', second)
        self.assertEqual(self.fake.paths.count('/cpu_ram_status.asp'), 1)
        self.assertEqual(self.fake.paths.count('/ajax_ethernet_ports.asp'), 1)
        self.fake.responses['/cpu_ram_status.xml'] = '<info>'
        failed = exporter.scrape()
        self.assertIn('asus_router_collector_success{collector="hardware"} 0', failed)
        self.assertIn('asus_router_up 0', failed)

    def test_ac53_client_list_without_inner_braces(self):
        self.fake.responses['/appGet.cgi'] = '''{
"get_clientlist":"00:11:22:33:44:55":{"name":"private","isOnline":"true"},
"00:11:22:33:44:66":{"isOnline":"false"},"maclist":["00:11:22:33:44:55","00:11:22:33:44:66"]
}'''
        output = Exporter(self.client).scrape()
        self.assertIn('asus_router_clients{state="online"} 1', output)
        self.assertIn('asus_router_clients{state="offline"} 1', output)
        self.assertNotIn('00:11', output)
        self.assertNotIn('private', output)

    def test_ac53_wireless_log_has_one_rate_and_no_radio_prefix(self):
        self.fake.responses['/Main_WStatus_Content.asp'] = '''<textarea readonly="readonly" wrap="off">
MAC address : 00:11:22:33:44:55
OP Mode : AP
Channel : 11
Stations List
----------------------------------------
MAC               PSM PhyMode BW  MCS SGI STBC Rate Connect Time
00:11:22:33:44:66 Yes HTMIX   20M  15 NO  NO   130M 00:01:47
00:11:22:33:44:77 Yes HTMIX   20M   7 NO  Yes   65M 00:13:16
MAC address : 00:11:22:33:44:88
OP Mode : AP
Channel : 52
Stations List
MAC               PSM PhyMode BW  MCS SGI STBC Rate Connect Time
00:11:22:33:44:99 NO  N/A     N/A   6 NO  NO   263M 00:00:24
</textarea>'''
        output = Exporter(self.client).scrape()
        self.assertIn('asus_router_wireless_stations{radio="0"} 2', output)
        self.assertIn('asus_router_wireless_stations{radio="1"} 1', output)
        self.assertIn('asus_router_wireless_mean_link_speed_bits_per_second{radio="0",direction="unspecified"} 97500000', output)
        self.assertIn('asus_router_wireless_mean_link_speed_bits_per_second{radio="1",direction="unspecified"} 263000000', output)
        self.assertNotIn('00:11', output)

    def test_traffic_counters_and_missing_data(self):
        self.fake.responses['/update.cgi'] = """netdev = {
 'WIRED':{rx:0x0,tx:0x0}
,'BRIDGE':{rx:0xf,tx:0x10}
,'WIRELESS0':{rx:0x10,tx:0x2a}
,'WIRELESS1':{rx:0x100000000,tx:0xff}
,'PRIVATE':{rx:0x1,tx:0x2}
}"""
        exporter = Exporter(self.client)
        output = exporter.scrape()
        self.assertIn('asus_router_network_bytes_total{interface="WIRELESS0",direction="tx"} 42', output)
        self.assertIn('asus_router_network_bytes_total{interface="WIRELESS1",direction="rx"} 4294967296', output)
        self.assertIn('asus_router_network_bytes_total{interface="WIRED",direction="rx"} 0', output)
        self.assertNotIn('PRIVATE', output)
        self.assertIn('asus_router_up 1', output)
        self.fake.responses['/update.cgi'] = 'netdev = {}'
        failed = exporter.scrape()
        self.assertIn('asus_router_collector_success{collector="traffic"} 0', failed)
        self.assertNotIn('asus_router_network_bytes_total', failed)
        self.assertIn('asus_router_up 0', failed)
        self.fake.responses['/update.cgi'] = None
        self.assertIn('asus_router_collector_success{collector="traffic"} 0', exporter.scrape())

    def test_failed_login_is_attempted_once_per_scrape(self):
        self.client.password = 'bad'
        exporter = Exporter(self.client)
        self.assertIn('asus_router_up 0', exporter.scrape())
        self.assertIn('asus_router_up 0', exporter.scrape())
        self.assertEqual(self.fake.logins, 1)
        self.assertEqual(self.fake.paths, [])

    def test_repeated_login_redirect_stops_collectors_and_backs_off(self):
        exporter = Exporter(self.client)
        self.fake.responses['/ajax_status.xml'] = (
            "<HTML><HEAD><script>top.location.href='/Main_Login.asp';</script></HEAD></HTML>"
        )
        first = exporter.scrape()
        self.assertIn('asus_router_up 0', first)
        self.assertIn('asus_router_collector_success{collector="hardware"} 0', first)
        self.assertNotIn('asus_router_memory_bytes', first)
        self.fake.responses.clear()
        self.assertIn('asus_router_up 0', exporter.scrape())
        self.assertEqual(self.fake.logins, 2)
        exporter.login_retry_after = 0
        self.assertIn('asus_router_up 1', exporter.scrape())

    def test_partial_collector_failure_preserves_other_metrics(self):
        for body in ('not a valid response', 'get_wan_lan_status = {"portSpeed":[]};'):
            with self.subTest(body=body):
                self.fake.responses['/ajax_ethernet_ports.asp'] = body
                output = Exporter(self.client).scrape()
                self.assertIn('asus_router_up 0', output)
                self.assertIn('asus_router_collector_success{collector="ethernet"} 0', output)
                self.assertIn('asus_router_collector_success{collector="wireless"} 1', output)
                self.assertIn('asus_router_uptime_seconds 123', output)

    def test_wireless_empty_and_multiple_radios(self):
        page = '<textarea id="wl_log">OP Mode : AP\nChannel : 6\nStations List\nOP Mode : AP\nChannel : 36\nStations List\nMain AA:BB:CC:DD:EE:FF VHT 6M 6M\n</textarea>'
        self.assertEqual(parse_wireless(page), [(6, 0), (36, 1)])
        with self.assertRaises(RouterError):
            parse_wireless('<html>no wireless log</html>')

    def test_wireless_rates_are_averaged_per_radio_and_direction(self):
        self.fake.responses['/Main_WStatus_Content.asp'] = '''<textarea id="wl_log">
OP Mode : AP
Channel : 6
Stations List
idx MAC PhyMode TX_RATE RX_RATE
Main AA:BB:CC:DD:EE:FF VHT 6.5M 13M
Main AA:BB:CC:DD:EE:01 VHT 19.5M -
OP Mode : AP
Channel : 36
Stations List
idx MAC RSSI RX_RATE TX_RATE
Main AA:BB:CC:DD:EE:02 -60 526M 866M
OP Mode : AP
Channel : 48
Stations List
Main AA:BB:CC:DD:EE:03 VHT 6M 6M
</textarea>'''
        output = Exporter(self.client).scrape()
        rates = [line for line in output.splitlines() if 'mean_link_speed' in line]
        self.assertCountEqual(rates, [
            'asus_router_wireless_mean_link_speed_bits_per_second{radio="0",direction="tx"} 13000000',
            'asus_router_wireless_mean_link_speed_bits_per_second{radio="0",direction="rx"} 13000000',
            'asus_router_wireless_mean_link_speed_bits_per_second{radio="1",direction="tx"} 866000000',
            'asus_router_wireless_mean_link_speed_bits_per_second{radio="1",direction="rx"} 526000000',
        ])
        self.assertIn('asus_router_wireless_stations{radio="2"} 1', output)
        self.assertNotIn('AA:BB:CC', output)
        self.assertIn('asus_router_up 1', output)

    def test_wireless_log_in_javascript_comment(self):
        page = '''<script>var nvram_dump_String = function(){/*
OP Mode : AP
Channel : 6
Stations List
OP Mode : AP
Channel : 36
Stations List
Main AA:BB:CC:DD:EE:FF VHT 6M 6M
*/}.toString().slice(14,-3);</script><textarea id="wl_log"></textarea>'''
        self.assertEqual(parse_wireless(page), [(6, 0), (36, 1)])


if __name__ == '__main__':
    unittest.main()
