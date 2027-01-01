# ASUS router Prometheus exporter

Dockerban futó, olvasásra használt Prometheus exporter ASUSWRT routerhez. A router által elérhetővé tett CPU-, memória-, üzemidő-, Ethernet-, rádió-, Wi-Fi-állomás- és kliensadatokból készít metrikákat. A bejelentkezésen kívül csak olvasó lekérdezéseket küld a megadott routernek; nem változtatja meg a konfigurációt.

## Indítás Docker Compose-zal

Másold a mintát egy helyi konfigurációs fájlba:

```bash
cp .env.example .env
```

A `.env` fájlban add meg a saját értékeidet:

- `ASUS_ROUTER_URL`: a router helyi webes címe a protokollal együtt.
- `ASUS_USERNAME`, `ASUS_PASSWORD`: a router adminisztrátori felhasználóneve és jelszava. A mintában egyszeres idézőjelek szerepelnek, hogy a Compose a jelszóban lévő dollárjeleket is szó szerint kezelje. Ha az érték idézőjelet vagy fordított perjelet tartalmaz, a Compose `.env` szintaxisának megfelelően kell escape-elni.
- `EXPORTER_BIND_ADDRESS`: a gép hálózati címe, amelyen a metrikavégpont figyel.
- `EXPORTER_HOST_PORT`: a gépen használt port.
- `ASUS_TIMEOUT`: egy routerkérés maximális várakozási ideje másodpercben.

A mintában a metrikavégpont csak a helyi gépen érhető el. Ha a Prometheus másik gépen fut, állíts be számára elérhető címet, és tűzfallal korlátozd a hozzáférést. A metrikavégpont nem kér hitelesítést.

```bash
docker compose up --build -d
docker compose logs -f asus-exporter
```

A leállításhoz:

```bash
docker compose down
```

A Prometheus célcíme az exporter gazdagépének címe és az `EXPORTER_HOST_PORT` értéke. A metrikák útvonala `/metrics`. Egy gyűjtés a támogatott funkcióktól függően jellemzően öt vagy hat egymás utáni routerkérést indít. Az első gyűjtéskor a bejelentkezés és a firmware felismerése további kérésekkel járhat. A CPU-kihasználtsághoz két sikeres mérés kell.

### ASUS RT-AC53 AP módban

Az ASUSWRT `3.0.0.4.380_9883` verzióján az exporter automatikusan felismeri a régebbi XML-formátumú CPU- és memóriaadatokat, a klienslistát és a Wi-Fi-naplót. Az élő teszten a `status`, `hardware`, `clients`, `wireless` és `traffic` gyűjtő működött. A firmware nem adott portonkénti Ethernet-állapotot vagy sebességet, így ezen az AP-n a két Ethernet-panel üres marad.

Az exporter az első HTTP 404 válasz után kihagyja a hiányzó forgalmi végpontot, XML-es hardveradatok esetén pedig a hiányzó Ethernet-végpontot is. A korábban sikeres gyűjtő későbbi hibáját továbbra is jelzi. Firmware-csere után indítsd újra az exportert, hogy újra felismerje az elérhető funkciókat.

### Második AP ugyanazon a gépen

Egy exporter egy AP-t figyel. A már futó példány mellett a másodikhoz készíts külön `.env.ap2` fájlt a mintából. Add meg a második AP címét és belépési adatait, majd válassz szabad portot, például `EXPORTER_HOST_PORT=9989`. A két példány saját munkamenetet és CPU-mérési előzményt használ.

```bash
docker compose -p asus-ap2 --env-file .env.ap2 up --build -d
```

A külön projektnévvel az első konténer változatlanul fut tovább. A Prometheusban ugyanahhoz a jobhoz add hozzá a második címet is. Ha a Prometheus közvetlenül az exporter gépén fut, és az első port 9988, a beállítás például így néz ki.

```yaml
scrape_configs:
  - job_name: asus
    static_configs:
      - targets: ["127.0.0.1:9988", "127.0.0.1:9989"]
```

Csak a második példányt a `docker compose -p asus-ap2 --env-file .env.ap2 down` paranccsal állíthatod le.

## Grafana-dashboard

Az importálható dashboard a [`dashboards/asus-router.json`](dashboards/asus-router.json) fájlban található. A Grafanában válaszd a **Dashboards → New → Import** menüpontot, töltsd fel a JSON-fájlt, majd válaszd ki azt a Prometheus-adatforrást, amelyik gyűjti az exporter metrikáit. Importálás után a `Job` és `Instance` választókkal jelölheted ki a kívánt exportert.

A dashboard külön mutatja a Prometheus és az exporter közötti kapcsolatot, valamint a router adatgyűjtőinek állapotát. A CPU az első sikeres gyűjtés után még nem feltétlenül látható, az Ethernet-sebesség pedig csak ismert sebességű, aktív portnál jelenik meg. A Wi-Fi-rádiók számozása a firmware által jelentett sorrendet követi.

## Kész image használata

A GitHub Container Registrybe publikált image neve a repository tulajdonosából és nevéből áll. Az `<OWNER>`, `<REPOSITORY>` és `<VERSION>` helyére a megfelelő értékek kerülnek:

```bash
docker pull 'ghcr.io/<OWNER>/<REPOSITORY>:<VERSION>'
```

Az image a `latest` címkével is elérhető, ha a csomag már nyilvános. A Compose konfiguráció alapértelmezésben helyben épít. Kész image használatához a `compose.yaml` fájlban a `build` bejegyzést cseréld a kívánt verziót megjelölő `image` bejegyzésre, majd indítsd `docker compose up -d` paranccsal. A konfigurációt továbbra is a helyi `.env` adja meg.

## Automatikus ellenőrzés és kiadás

A GitHub Actions a fő ágra érkező pushnál és pull requestnél futtatja a teszteket, átvizsgálja a forrást titkok után, felépíti az image-et, majd a Trivy segítségével ismert sérülékenységeket és titkokat keres benne. A vizsgálat hetente automatikusan megismétlődik. A pipeline bármilyen jelentett súlyosságú sérülékenységnél megáll; ez az ismert adatbázisokra épülő ellenőrzés nem bizonyítja, hogy az image minden hibától mentes, és egy később felfedezett CVE a korábban kiadott image-et is érintheti.

A fő ágra kerülő, minden ellenőrzésen átment változat automatikusan új GHCR image-et és GitHub Release-t kap. Az első verzió után a `feat:` kezdetű commit kisebb verziót növel, a `!` jelölésű vagy `BREAKING CHANGE:` szöveget tartalmazó commit nagyobb verziót növel; a többi változtatás javítóverziót növel. A kiadás teljes verziócímkét és `latest` címkét kap. A pipeline kizárólag a GitHub által biztosított rövid életű tokent használja, külön registryjelszó nem szükséges.

A GHCR az új csomagot alapértelmezés szerint privátként hozhatja létre, a repository nyilvánosságától függetlenül. Az első sikeres kiadás után a csomag GitHub-beállításaiban a láthatóság külön állítható nyilvánosra.

## Adatkezelés

A router címét, a bejelentkezési adatokat és az esetleges gépspecifikus portot csak a helyi `.env` fájlban add meg. Ez a fájl Gitből és a Docker build kontextusából is ki van zárva. A buildbe kizárólag az exporter forráskódja és a Dockerfile kerül; a korábban elkészített helyi routerleltár nem. A konténer futás közben nem küld telemetriát vagy metrikát külső szolgáltatásnak: a megadott routerhez kapcsolódik, és a beállított metrikavégponton válaszol a bejövő kérésekre. Docker image építésekor az alap image beszerzéséhez a Docker kapcsolatba léphet az image registryvel.

A metrikák nem tartalmaznak kliensenkénti MAC-, IP-, SSID- vagy eszköznévcímkéket. Az adminisztrátori adatok környezeti változóként kerülnek a konténerbe, ezért a Dockerhez hozzáférő felhasználók megtekinthetik őket. A `.env` fájlt ne oszd meg, és a fájl jogosultságait korlátozd. Az exporter és a Prometheus között használt kapcsolat és maga a metrikavégpont nincs külön titkosítva vagy hitelesítve.

Ha a router webes felülete HTTP-t használ, a bejelentkezési adatokat az exporter és a router közötti kapcsolat nem titkosítja. Megbízható tanúsítvánnyal működő routeres HTTPS esetén HTTPS-cím adható meg; a tanúsítványellenőrzés aktív. A router firmware-e korlátozhatja az egyidejű adminisztrátori munkameneteket, ezért az exporter bejelentkezése hatással lehet a webes bejelentkezésre.

## Metrikák

| Metrika | Jelentés |
| --- | --- |
| `asus_router_up` | 1, ha az összes támogatott gyűjtő sikeresen válaszolt, egyébként 0. |
| `asus_router_collector_success{collector}` | Az elérhető gyűjtők állapota (`status`, `hardware`, `ethernet`, `clients`, `wireless`, `traffic`). |
| `asus_router_scrape_duration_seconds` | Az aktuális routerlekérdezés időtartama. |
| `asus_router_uptime_seconds` | A router üzemideje. |
| `asus_router_radio_enabled{band}` | A router által jelentett rádióállapot. |
| `asus_router_memory_bytes{state}` | A firmware által jelentett teljes, használt és szabad memória. |
| `asus_router_cpu_utilization_ratio{core}` | Két sikeres mérés közötti CPU-kihasználtság. |
| `asus_router_ethernet_link_up{port}` | Portonkénti kapcsolati állapot. |
| `asus_router_ethernet_link_speed_bits_per_second{port}` | Ismert, csatlakoztatott port sebessége. |
| `asus_router_clients{state}` | A router által jelentett online, offline vagy ismeretlen állapotú kliensek száma. |
| `asus_router_wireless_channel{radio}` | A Wi-Fi-naplóban szereplő csatorna. |
| `asus_router_wireless_stations{radio}` | A Wi-Fi-naplóban felsorolt állomások száma. |
| `asus_router_wireless_mean_link_speed_bits_per_second{radio,direction}` | Az állomások átlagos Wi-Fi-kapcsolati sebessége rádiónként, bit/s-ban. |
| `asus_router_network_bytes_total{interface,direction}` | Interfészenként fogadott (`rx`) és küldött (`tx`) bájtok számlálói. |

A **Mean Wi-Fi link speed** panel a rádiós kapcsolat névleges sebességét mutatja. Az exporter a Wi-Fi-napló `TX_RATE` és `RX_RATE` oszlopainak `M` végű értékeit (például `6.5M`) irányonként átlagolja. Az RT-AC53 egyetlen `Rate` oszlopot ad meg, ezért a címke `direction="unspecified"`. Ha nincs értelmezhető minta, az adatsor kimarad.

A **Traffic by interface** panel a bájtszámlálók változásából számítja a forgalmat bit/s-ban. Az RT-AC53 a `WIRELESS0`, `WIRELESS1`, `BRIDGE` és `WIRED` interfészeket jelentette. A hídon és a rádiókon ugyanaz a forgalom is megjelenhet, ezért az értékeket ne add össze. A teszt során a `WIRED` számlálók nullán maradtak, így ezekből nem állapítható meg a vezetékes kapcsolat állapota.

A `radio` a firmware naplójában szereplő rádiók sorrendjét jelenti; más firmware-en eltérhet a sorrend. A klienslista és a Wi-Fi-napló külön adatforrás: AP módban a klienslista vezetékesnek mutathat Wi-Fi-eszközöket is. A hiányzó adatot az exporter nem helyettesíti nullával. Részleges hiba esetén a sikeres gyűjtők adatai továbbra is rendelkezésre állnak, és a gyűjtők állapota külön vizsgálható.

Sikertelen bejelentkezés vagy ismételt visszairányítás után az exporter 60 másodpercig szünetelteti a bejelentkezési kísérleteket. Az RT-AC53 egyszerre egy gépről engedett adminisztrátori hozzáférést. Ha a webes felület máshol nyitva van, használd a kijelentkezés gombot, vagy várd meg a munkamenet lejártát.

## Fejlesztői ellenőrzés

```bash
python3 -m unittest -v
```

A tesztek szimulált routerválaszokat használnak. Más ASUSWRT-verziók adatformátuma és bejelentkezési folyamata eltérhet. Egy új AP ellenőrzéséhez nézd meg a `/metrics` válaszában az `asus_router_collector_success` értékeket. A sikeres gyűjtést az `asus_router_up 1` jelzi. Az opcionális kapcsolati sebesség hiánya ezt nem befolyásolja.
