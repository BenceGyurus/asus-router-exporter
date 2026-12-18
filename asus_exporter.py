#!/usr/bin/env python3
"""Read-only Prometheus exporter for ASUSWRT's AP-mode web interface."""

import argparse
import base64
import http.cookiejar
import html
from html.parser import HTMLParser
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG = logging.getLogger("asus_exporter")
ASSIGNMENT = r"\b%s\s*=\s*(\{[^;]*?\})\s*;"


class RouterError(Exception):
    pass


class SameOriginRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        if (old.scheme, old.netloc) != (new.scheme, new.netloc):
            raise RouterError("Router redirected to a different origin")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def js_object(body, name):
    match = re.search(ASSIGNMENT % re.escape(name), body, re.DOTALL)
    if not match:
        raise RouterError("Missing %s object" % name)
    try:
        return json.loads(match.group(1))
    except (ValueError, TypeError) as exc:
        raise RouterError("Invalid %s object" % name) from exc


def parse_status(body):
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise RouterError("Invalid status XML") from exc
    result = {}
    for node in root:
        key, sep, value = (node.text or "").partition("=")
        if sep:
            result[key.strip()] = value.strip()
    if not result:
        raise RouterError("Missing status values")
    return result


class WirelessLogParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.active = False
        self.found = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "textarea" and dict(attrs).get("id") == "wl_log":
            self.active = self.found = True

    def handle_endtag(self, tag):
        if tag.lower() == "textarea":
            self.active = False

    def handle_data(self, data):
        if self.active:
            self.parts.append(data)


def parse_wireless(body):
    parser = WirelessLogParser()
    parser.feed(body)
    if not parser.found:
        raise RouterError("Missing wireless log")
    log = html.unescape("".join(parser.parts))
    if not log.strip():
        # Stock ASUSWRT embeds the initial log in a JavaScript block comment;
        # its page script copies that text into the initially empty textarea.
        embedded = re.search(r"\bvar\s+nvram_dump_String\s*=\s*function\s*\(\s*\)\s*\{\s*/\*(.*?)\*/\s*\}", body, re.DOTALL)
        if not embedded:
            raise RouterError("Missing embedded wireless log")
        log = embedded.group(1)
    # Each radio's section has its own Channel and Stations List.
    blocks = re.split(r"(?=^OP Mode\s*:)", log, flags=re.MULTILINE)
    result = []
    for block in blocks:
        channel = re.search(r"^Channel\s*:\s*(\d+)", block, re.MULTILINE)
        if not channel or "Stations List" not in block:
            continue
        stations = re.findall(r"(?im)^\s*\S+\s+(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\s+", block)
        result.append((int(channel.group(1)), len(stations)))
    if not result:
        raise RouterError("Wireless log contains no radio sections")
    return result


def metric(name, value, labels=None):
    if labels:
        def esc(value):
            return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')
        suffix = "{" + ",".join('%s="%s"' % (key, esc(value)) for key, value in labels.items()) + "}"
    else:
        suffix = ""
    return "%s%s %s" % (name, suffix, value)


class RouterClient:
    def __init__(self, base_url, username, password, timeout):
        parsed = urllib.parse.urlsplit(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment or parsed.path not in ("", "/"):
            raise ValueError("Router URL must be an http(s) origin, without a path")
        self.base = base_url.rstrip("/")
        self.username, self.password, self.timeout = username, password, timeout
        self.cookies = http.cookiejar.CookieJar()
        # Ignore proxy environment variables for a local router. Default TLS verification stays enabled.
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), SameOriginRedirect(), urllib.request.HTTPCookieProcessor(self.cookies))

    def request(self, path, data=None):
        headers = {"User-Agent": "asus-prometheus-exporter/1.0", "Referer": self.base + "/index.asp"}
        if path == "/login.cgi" and data is not None:
            headers.update({"Origin": self.base, "Referer": self.base + "/Main_Login.asp"})
        req = urllib.request.Request(self.base + path, data=data, headers=headers)
        try:
            with self.opener.open(req, timeout=self.timeout) as response:
                final = urllib.parse.urlsplit(response.geturl())
                origin = urllib.parse.urlsplit(self.base)
                if (final.scheme, final.netloc) != (origin.scheme, origin.netloc):
                    raise RouterError("Router redirected to a different origin")
                return response.read(4 * 1024 * 1024 + 1).decode("utf-8", errors="replace")
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise RouterError("Router request failed") from exc

    def login(self):
        token = base64.b64encode((self.username.strip() + ":" + self.password).encode()).decode()
        payload = urllib.parse.urlencode({"login_authorization": token, "group_id": "", "action_mode": "", "action_script": "", "action_wait": "", "current_page": "", "next_page": "index.asp", "login_captcha": ""}).encode()
        self.request("/login.cgi", payload)
        if not any(cookie.name == "asus_token" and cookie.value for cookie in self.cookies):
            raise RouterError("Login did not return an asus_token; check credentials, session limits or CAPTCHA")

    def get(self, path):
        if not any(cookie.name == "asus_token" and cookie.value for cookie in self.cookies):
            self.login()
        try:
            body = self.request(path)
        except RouterError as exc:
            if not isinstance(exc.__cause__, urllib.error.HTTPError) or exc.__cause__.code not in (401, 403):
                raise
            body = "login_authorization"
        if "login_authorization" in body or "Main_Login.asp" in body and len(body) < 4000:
            self.cookies.clear()
            self.login()
            body = self.request(path)
            if "login_authorization" in body:
                raise RouterError("Router session expired after login")
        if len(body) > 4 * 1024 * 1024:
            raise RouterError("Router response too large")
        return body


class Exporter:
    def __init__(self, client):
        self.client = client
        self.lock = threading.Lock()
        self.cpu_previous = {}
        self.login_retry_after = 0

    def scrape(self):
        with self.lock:
            return self._scrape()

    def _scrape(self):
        start = time.monotonic()
        lines, results = [], {}

        # A failed login must not be repeated once per collector.
        if not any(cookie.name == "asus_token" and cookie.value for cookie in self.client.cookies):
            try:
                if time.monotonic() < self.login_retry_after:
                    raise RouterError("Login retry is temporarily paused")
                self.client.login()
                self.login_retry_after = 0
            except RouterError as exc:
                if time.monotonic() >= self.login_retry_after:
                    self.login_retry_after = time.monotonic() + 60
                LOG.warning("Router login failed: %s", exc)
                names = ("status", "hardware", "ethernet", "clients", "wireless")
                return "\n".join([*(metric("asus_router_collector_success", 0, {"collector": name}) for name in names), metric("asus_router_up", 0), metric("asus_router_scrape_duration_seconds", "%.6f" % (time.monotonic() - start))]) + "\n"

        def collect(name, fn):
            if not any(cookie.name == "asus_token" and cookie.value for cookie in self.client.cookies):
                results[name] = 0
                return
            try:
                values = fn()
                lines.extend(values)
                results[name] = 1
            except (RouterError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                LOG.warning("Collector %s failed: %s", name, exc)
                results[name] = 0
                if not any(cookie.name == "asus_token" and cookie.value for cookie in self.client.cookies):
                    self.login_retry_after = time.monotonic() + 60

        def status():
            status = parse_status(self.client.get("/ajax_status.xml"))
            out = []
            uptime = re.search(r"\((\d+) secs since boot\)", status.get("uptimeStr", ""))
            if uptime:
                out.append(metric("asus_router_uptime_seconds", int(uptime.group(1))))
            for idx, band in enumerate(("2.4GHz", "5GHz", "5GHz-2")):
                val = status.get("wlan%d_radio_flag" % idx)
                if val in ("0", "1"):
                    out.append(metric("asus_router_radio_enabled", val, {"band": band}))
            if not out:
                raise RouterError("Missing supported status metrics")
            return out

        def hardware():
            body = self.client.get("/cpu_ram_status.asp")
            cpu, memory = js_object(body, "cpuInfo"), js_object(body, "memInfo")
            out = [metric("asus_router_memory_bytes", int(memory[k]) * 1024, {"state": k}) for k in ("total", "used", "free")]
            for core, values in cpu.items():
                total, used = int(values["total"]), int(values["usage"])
                old = self.cpu_previous.get(core)
                if old and total > old[0] and 0 <= used - old[1] <= total - old[0]:
                    out.append(metric("asus_router_cpu_utilization_ratio", (used - old[1]) / (total - old[0]), {"core": core}))
                self.cpu_previous[core] = (total, used)
            return out

        def ethernet():
            data = js_object(self.client.get("/ajax_ethernet_ports.asp"), "get_wan_lan_status")
            out = []
            for port, state in data["portSpeed"].items():
                if state not in ("X", "M", "G"):
                    continue
                out.append(metric("asus_router_ethernet_link_up", int(state != "X"), {"port": port}))
                if state in ("M", "G"):
                    out.append(metric("asus_router_ethernet_link_speed_bits_per_second", {"M": 100000000, "G": 1000000000}[state], {"port": port}))
            if not out:
                raise RouterError("No recognized Ethernet port states")
            return out

        def clients():
            body = self.client.get("/appGet.cgi?hook=" + urllib.parse.quote("get_clientlist()", safe=""))
            obj = json.loads(body)["get_clientlist"]
            if not isinstance(obj, dict):
                raise RouterError("Invalid client list")
            clients = [v for k, v in obj.items() if k != "maclist" and isinstance(v, dict)]
            counts = {"online": 0, "offline": 0, "unknown": 0}
            for client in clients:
                state = {"1": "online", "0": "offline"}.get(str(client.get("isOnline", "")), "unknown")
                counts[state] += 1
            return [metric("asus_router_clients", count, {"state": state}) for state, count in counts.items()]

        def wireless():
            radios = parse_wireless(self.client.get("/Main_WStatus_Content.asp"))
            out = []
            # The stock log lists the radios in order, not with a stable band label.
            for i, (channel, count) in enumerate(radios):
                labels = {"radio": str(i)}
                out.extend([metric("asus_router_wireless_channel", channel, labels), metric("asus_router_wireless_stations", count, labels)])
            return out

        for name, fn in (("status", status), ("hardware", hardware), ("ethernet", ethernet), ("clients", clients), ("wireless", wireless)):
            collect(name, fn)
        lines.extend(metric("asus_router_collector_success", value, {"collector": name}) for name, value in results.items())
        lines.append(metric("asus_router_up", int(all(results.values()))))
        lines.append(metric("asus_router_scrape_duration_seconds", "%.6f" % (time.monotonic() - start)))
        return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--router-url", default=os.environ.get("ASUS_ROUTER_URL"))
    parser.add_argument("--listen", default=os.environ.get("EXPORTER_LISTEN", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("EXPORTER_PORT", "9988")))
    parser.add_argument("--timeout", type=float, default=float(os.environ.get("ASUS_TIMEOUT", "5")))
    args = parser.parse_args()
    if not args.router_url:
        parser.error("Set ASUS_ROUTER_URL or pass --router-url")
    username, password = os.environ.get("ASUS_USERNAME"), os.environ.get("ASUS_PASSWORD")
    if not username or not password:
        parser.error("Set ASUS_USERNAME and ASUS_PASSWORD environment variables")
    if args.timeout <= 0 or not 1 <= args.port <= 65535:
        parser.error("Timeout must be positive and port must be 1–65535")
    try:
        exporter = Exporter(RouterClient(args.router_url, username, password, args.timeout))
    except ValueError as exc:
        parser.error(str(exc))

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if urllib.parse.urlsplit(self.path).path != "/metrics":
                self.send_error(404)
                return
            body = exporter.scrape().encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *values):
            LOG.info(fmt, *values)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    server = ThreadingHTTPServer((args.listen, args.port), Handler)
    LOG.info("Listening on %s:%s", args.listen, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
