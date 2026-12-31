# Villa Atlantic — strona wynajmu

Strona statyczna (jeden plik `index.html`) dla willi Villa Atlantic w Puerto de Santiago na Teneryfie.

---

## Jak edytować kalendarz dostępności (instrukcja dla mamy)

Strona automatycznie pokazuje zajęte dni z dwóch Twoich kalendarzy Google:

- **Villa Atlantic — Cliffs** (góra)
- **Villa Atlantic — Gardens** (dół)

**Nic na stronie nie edytujesz.** Wszystko robisz w aplikacji Google Calendar na telefonie albo w przeglądarce (`calendar.google.com`).

### Jak dodać zajęty termin (rezerwację)

1. Otwórz Google Calendar na telefonie.
2. Upewnij się, że patrzysz na właściwy kalendarz — **Cliffs** dla góry albo **Gardens** dla dołu (w ustawieniach możesz wyłączyć widok innych kalendarzy).
3. Kliknij "+" w prawym dolnym rogu → **Wydarzenie**.
4. W tytule wpisz np. `REZERWACJA — 4 osoby` (treść nie ma znaczenia, liczy się tylko zakres dat).
5. Ustaw datę rozpoczęcia (check-in) i datę zakończenia (check-out). **Ważne**: data końcowa to dzień wymeldowania — jeśli gość wyjeżdża 15 maja, wpisz 15 maja jako koniec.
6. Włącz **"Cały dzień"**.
7. W "Kalendarz" wybierz **Villa Atlantic — Cliffs** lub **Villa Atlantic — Gardens** (zależnie, który apartament).
8. Zapisz.

Zajęte dni pojawią się na stronie w ciągu kilkunastu minut (synchronizacja co 15 minut).

### Jak edytować / usunąć rezerwację

W Google Calendar kliknij na wydarzenie → **Edytuj** albo **Kosz**.

### Uwaga: ta sama data dla góry i dołu = cała willa zajęta

Na stronie w widoku "Cała willa":

- Jeśli **obie** (góra i dół) są zajęte tego samego dnia → dzień pokazuje się jako **zajęty**.
- Jeśli **tylko jedna** z nich jest zajęta → dzień pokazuje się jako **częściowo zajęty** (jeden apartament wciąż wolny).

### Jeśli ktoś rezerwuje całą willę

Dodaj wydarzenie w **obu** kalendarzach (Cliffs + Gardens) na te same daty.

---

## Synchronizacja Airbnb / Booking.com (`scripts/channel_sync.py`)

Google Calendar jest jedynym źródłem prawdy. Krok "Sync Airbnb / Booking" w `sync-ical.yml`:

1. pobiera eksport iCal każdego ogłoszenia (sekret `CHANNEL_ICAL_URLS`, JSON
   `{"airbnb-villa": "<url>", ...}` z dokładnie 5 kluczami z `LISTINGS` w skrypcie, łącznie z
   `airbnb-villa`; inaczej krok kończy się błędem i nie zmienia ani Google, ani plików mirror) i trzyma w
   kalendarzach Google dokładnie jedno wydarzenie na rezerwację (konto
   `villa-calendar-sync@claude-cod2.iam.gserviceaccount.com`, sekret `GOOGLE_SERVICE_ACCOUNT_JSON`,
   prawo "Wprowadzanie zmian w wydarzeniach" w obu kalendarzach);
2. publikuje `https://atlanticvilla.net/ical/mirror/<ogłoszenie>.ics`: zajęte noce danego mieszkania
   bez rezerwacji z tego samego ogłoszenia. Zaimportowane są 4: `airbnb-cliffs`, `airbnb-gardens`
   (Airbnb, nazwa "Google Calendar (Villa)") i `booking-cliffs`, `booking-gardens` (Booking,
   połączenie "Villa sync (Google)"). **`airbnb-villa.ics` nie importuj**: willa jest w Airbnb
   połączona z Cliffs i Gardens, więc blokada zaimportowana na willę zamyka oba mieszkania. Willę
   zamyka samo połączenie ogłoszeń.

Eksport Airbnb nie pokazuje blokad z własnego importu ogłoszenia, więc dostępność sprawdza się na
publicznej stronie ogłoszenia (np. `airbnb.com/rooms/<id>?check_in=...&check_out=...`).

**Ręczna blokada na Airbnb** zostaje, gdy termin zwolni się w Google. Eksport Airbnb ją pokazuje, więc
każdy przebieg porównuje go z Google. Noc zamknięta na Airbnb i wolna w Google przez ponad dobę
trafia raz do issue z etykietą `portal-blocks`. Minimum nocy, wyprzedzenie, przygotowanie i okno
rezerwacji nie dają zgłoszenia. Stan jest w `ical/manual_blocks.json` (`reported` = zgłoszona). Blokady
przy samym dzisiejszym dniu (do 7 nocy) albo za oknem rezerwacji wyglądają jak te ustawienia, więc
zgłoszenie przychodzi dopiero, gdy się od nich oddzielą. 1-2 noce zamknięte ręcznie zaraz po trwającym
pobycie z Airbnb wyglądają jak przygotowanie i nie są zgłaszane. Ręcznych blokad na Bookingu nic nie wykrywa:
jego eksport ma same rezerwacje, a przyczynę zamknięcia nocy widać tylko w extranecie po zalogowaniu.

W extranecie Bookingu (Synchronizuj kalendarze -> "Zdecyduj, co chcesz eksportować") musi zostać
**"Tylko zarezerwowane daty"**. Druga opcja może wysyłać też ręczne zamknięcia, które wtedy
trafią do Google jako "Booking · ..." i będą blokować Airbnb.

Zepsuty feed nic nie kasuje: jego rezerwacje zostają w Google i dalej blokują pozostałe platformy,
a run kończy się na czerwono (alert przez `alert-router.yml`). Ten sam alert przy spadku z >= 2
rezerwacji do 0. Jeśli to prawda (np. dwa odwołania naraz), usuń w Google wpisy automatyczne tego
ogłoszenia, wtedy następny przebieg jest zielony (chyba że to były wszystkie przyszłe pobyty
mieszkania, wtedy patrz niżej).

Gdy z kalendarza mieszkania znikną naraz wszystkie (>= 2) przyszłe pobyty, run też kończy się na
czerwono (to samo issue z `alert-router.yml`; maila "calendar wipe BLOCKED" nie ma, bo repo nie ma
sekretów pocztowych), a w logu kroku "Fetch, guard, sanitize, log" jest "WIPE blocked for <mieszkanie>" i
linie `vanished:` z datami. Strona i pliki mirror trzymają wtedy stary stan, ale nowe rezerwacje z
Airbnb/Bookingu dla tego mieszkania nie trafiają do Google ani na drugą platformę, a nowe wpisy
ręczne w Google nie trafiają na Airbnb/Booking, więc do decyzji blokuj je ręcznie. Jeśli usunięcie
było przypadkiem, przywróć wpisy z Kosza w Google Calendar. Jeśli było celowe (np. dwa odwołania
naraz), uruchom Actions -> Sync iCal feeds -> Run workflow z `confirm_wipe_apt` = `cliffs` albo
`gardens` (małymi literami). Gdy taki run pokaże się jako "cancelled" (inny wszedł w kolejce na jego
miejsce), uruchom go jeszcze raz.
Zasady i powody są w docstringu
skryptu, testy logiki są w `tests/test_channel_sync.py`.

Gdy krok zapisał coś w Google, workflow od razu uruchamia się jeszcze raz, żeby strona pokazała
nową lub odwołaną rezerwację po 1-2 minutach, a nie po kwadransie.

Workflow co 15 minut odpala Cloudflare Worker `villa-atlantic-sync-trigger` z katalogu `trigger/`
(konto Cloudflare `pgrzegorczyk6@gmail.com`, wdrożony 08.11.2026; cron GitHuba to tylko zapas, w
praktyce co 2-11 h). Potem Airbnb i Booking same pobierają pliki co kilka godzin. Pilną rezerwację
przepchniesz od razu: Actions -> Sync iCal feeds -> Run workflow, potem "Odśwież połączenie" w
Bookingu i "Refresh" przy imporcie w Airbnb.

Deploy (token Cloudflare z prawem Workers Scripts: Edit jest w
`~/.config/cloudflare/villa-atlantic.env`):

```
source ~/.config/cloudflare/villa-atlantic.env
cd trigger && npx wrangler deploy && npx wrangler secret put GITHUB_TOKEN
```

Sekret to fine-grained PAT `villa-atlantic-sync-trigger` (tylko to repo, Actions: Read and write,
kopia w `~/.config/villa-atlantic/github-trigger-token`). Gdy PAT przestanie działać (cofnięty),
Worker loguje błąd tylko w Cloudflare, bez alertu, a synchronizacja, a z nią canary (niżej), po cichu spada do crona GitHuba.
Dlatego co jakiś czas sprawdź w Actions, że runy `workflow_dispatch` idą co 15 minut.

Ręczna próba bez zapisu (z katalogu głównego repo):

```bash
GOOGLE_SERVICE_ACCOUNT_JSON="$(cat ~/.config/villa-atlantic/calendar-sync-sa.json)" \
CHANNEL_ICAL_URLS="$(cat .context/secrets/channel_urls.json)" \
uv run --no-project --with google-auth --with requests python scripts/channel_sync.py --dry-run
```

---

## Konfiguracja kalendarzy Google (gotowa, nic tu nie trzeba robić)

Kalendarze Cliffs i Gardens istnieją i są podłączone. Ta sekcja przyda się tylko wtedy, gdyby
trzeba było podłączyć je od nowa:

- Kalendarze **nie mogą być publiczne** (Ustawienia kalendarza -> "Uprawnienia dostępu" ->
  "Udostępnij publicznie" odznaczone). Publiczny link iCal z historii repo pokazywałby nazwiska
  gości; workflow sprawdza przy każdym przebiegu, że jest wyłączony.
- "Tajny adres w formacie iCal" każdego kalendarza (Ustawienia -> "Zintegruj kalendarz") jest
  sekretem GitHub Actions `CLIFFS_ICAL_URL` / `GARDENS_ICAL_URL`. Nie wklejaj go do kodu ani
  commita. Workflow zapisuje z niego oczyszczone `ical/cliffs.ics` i `ical/gardens.ics`, które czyta
  strona.
- Osoby, które wpisują rezerwacje, mają w obu kalendarzach "Wprowadzanie zmian w wydarzeniach";
  konto synchronizacji z Airbnb/Booking też (sekcja wyżej).

---

## Jak edytować treść strony

Otwórz `index.html` w edytorze tekstu (VS Code, Notepad++, TextEdit). Strona ma trzy języki w jednym pliku, przełączane po stronie przeglądarki (`pl` / `en` / `es`):

- Polski tekst: szukaj `data-lang="pl"`
- Angielski: szukaj `data-lang="en"`
- Hiszpański: szukaj `data-lang="es"`

Każdy widoczny tekst ma trzy wersje rodzeństwa (`en` → `pl` → `es`) w tym samym rodzicu. Edytując treść, zmień wszystkie trzy. Test `tests/test_html_integrity.py` pilnuje, żeby liczba `en`/`pl`/`es` była równa pod każdym rodzicem.

Teksty, których nie da się zrobić rodzeństwem `data-lang` (tytuł strony, meta/OG, temat e-maila formularza, etykiety lightboxa, etykiety strzałek kalendarza) siedzą w słowniku `I18N_META` w `<script>` — tam też trzy języki.

Zmień tekst, zapisz, wgraj zmiany na serwer (patrz: deploy).

### Osobne adresy po polsku i hiszpańsku

`atlanticvilla.net/pl/` i `atlanticvilla.net/es/` to ta sama strona w jednym języku, żeby Google mógł pokazać polską wersję Polakom, a hiszpańską Hiszpanom. **Nie edytuj `pl/index.html` ani `es/index.html`**: `scripts/build_lang_pages.py` robi je z `index.html`, a "Language pages" uruchamia go po każdej zmianie `index.html` na `main`. Tytuł i opisy po angielsku są w dwóch miejscach: w `<head>` i w `I18N_META`. Zmień oba naraz, inaczej testy i "Language pages" zgłoszą błąd.

> **Uwaga (kalendarz):** siatkę miesiąca rysuje skrypt w `index.html` (sekcja `CALENDAR`), bez bibliotek. Nazwy miesięcy i dni daje przeglądarka (`Intl`) w języku strony. Dopóki `ical/cliffs.ics` i `ical/gardens.ics` nie są wczytane, dni są szare i bez cen, a po błędzie jest komunikat z linkiem do kontaktu i przyciskiem ponowienia. Tak samo, gdy w kalendarzu jest wpis, którego skrypt nie rozumie. Wpisy powtarzalne działają tylko proste: co N dni, tygodni, miesięcy lub lat od daty początku (nie „w piątki i soboty", nie „w pierwszy piątek miesiąca"). Pilnuje tego `tests/test_calendar.py`.

---

## Deploy na GitHub Pages

Repo: `freezer3/atlantic-villa`. Domena: **`atlanticvilla.net`** (taka jest kolejność słów — nie `villaatlantic.net`).

Każda aktualizacja = commit + push do `main`. Strona odświeża się automatycznie w ~1 minutę. Nie ma kroku budowania.

Konfiguracja, gdyby trzeba było ją kiedyś odtworzyć:

- Settings → Pages → Source: "Deploy from a branch" → Branch: `main` / `/ (root)` → Save
- Plik `CNAME` w repo zawiera `atlanticvilla.net` — **nie usuwaj go**. To jedyne źródło prawdy o domenie: czyta go i GitHub Pages, i canary (niżej)
- Settings → Pages → Custom domain: `atlanticvilla.net` → Save → zaznacz "Enforce HTTPS"
- DNS (Cloudflare):
  - `A` → `185.199.108.153`, `185.199.109.153`, `185.199.110.153`, `185.199.111.153` (IP GitHub Pages)
  - `CNAME` `www` → `freezer3.github.io` (musi wskazywać na **obecnego** właściciela repo — po przeniesieniu repo między kontami trzeba go zaktualizować, inaczej `www` zwraca 404)
- Propagacja DNS trwa 10–60 minut

### Monitoring: canary (`.github/workflows/uptime.yml`)

Po każdym przebiegu synchronizacji kalendarzy, czyli co około 15 minut (cron GitHuba to tylko zapas, mediana co 7 h), pobiera **żywą** stronę i sprawdza, że naprawdę serwuje willę: HTTP 200 + treść naszej strony (nie parkingu domeny ani 404 GitHuba), oba kanały `ical/*.ics` i 4 importowane pliki `ical/mirror/*.ics` jako prawidłowy `BEGIN:VCALENDAR`, to, czy kalendarz na stronie umie odczytać oba kanały (gdy nie umie, np. przez wpis „co piątek i sobotę", goście widzą same szare dni), oraz certyfikat TLS ważny jeszcze ponad 14 dni.

Jeśli przyczyną jest konfiguracja Pages w repo (wyłączone Pages, skasowana domena, zmieniona gałąź) — canary **sam ją przywraca** i strona wraca bez udziału człowieka. Run i tak kończy się na czerwono, żeby awaria została w historii Actions.

Chwilowy błąd HTTP 5xx (np. pojedynczy 503 z CDN GitHub Pages), który po 2 minutach sam zniknął, a canary niczego nie musiał naprawiać ani nic nie znalazł w konfiguracji Pages, nie otwiera issue: run kończy się na zielono z ostrzeżeniem i raportem w podsumowaniu. Tak było 2026-08-08, 2026-08-23 i 2026-12-20 i za każdym razem nie było nic do zrobienia. Alarmuje jak dotąd każdy błąd, który trwa także przy ponownym sprawdzeniu, i każdy inny niż 5xx (cudza strona, zły plik kalendarza, TLS, DNS, 404), nawet krótki.

**Alert = issue na GitHubie** z etykietą `uptime` (GitHub wysyła o nim maila). Krok mailowy wysyła się tylko, gdy repo ma `ALERT_EMAIL`, `MAIL_USERNAME` i `MAIL_PASSWORD`; dziś ich nie ma. Stan awarii trzyma issue: jedno otwarte issue na całą awarię, kolejne przebiegi nie duplikują ani issue, ani maila, a gdy canary zobaczy zdrową stronę, sam dopisuje komentarz i zamyka issue.

Powód: 2026-08-02 ktoś wyłączył Pages w ustawieniach repo. DNS, TLS, sanitizer i godzinna synchronizacja kalendarzy działały dalej na zielono, a strona przez ten czas zwracała 404 GitHuba — bo nic nigdy nie pobierało żywej strony.

---

## Struktura plików

```
atlantic-villa/
├── index.html              ← jedyny plik strony (HTML + CSS + JS w jednym)
├── pl/, es/                ← robione z index.html, nie edytuj
├── sw.js                   ← trzyma obejrzane zdjęcia na urządzeniu gościa; podmienione zdjęcie (inny rozmiar pliku) stały gość zobaczy przy drugim wejściu; żeby to wyłączyć, zostaw w pliku samo `caches.delete('photos'); self.registration.unregister();`, nie kasuj go
├── README.md               ← ten plik
├── images/
│   ├── hero-poster.jpg     ← obraz wyświetlany zanim załaduje się wideo
│   ├── house/
│   │   ├── outside/        ← basen, klify (Pool1-4, Cliffs, Cliffs2)
│   │   ├── upstairs/       ← zdjęcia Cliffs: Bedroom1-3, Kitchen, Living, Taras1-7, etc.
│   │   └── downstairs/     ← zdjęcia Gardens
│   ├── location/           ← mapa lokalizacji
│   ├── surroundings/       ← plaża, miasto, góry, korty tenisowe
│   └── tiles/              ← kopie WebP (`srcset`) do kafelków i lightboxa (`-480`, `-960`, 800-1800 px), oryginał dopiero gdy trzeba; podmieniasz zdjęcie: zrób nowe kopie pod tymi samymi nazwami, np. `magick foto.JPG -auto-orient png:- | cwebp -q 80 -m 6 -resize 480 0 -o images/tiles/foto-480.webp -- -` (przy profilu Display P3 dodaj `-profile "/System/Library/ColorSync/Profiles/sRGB Profile.icc"`), i popraw `width`, `height` i liczby `w`
└── videos/
    └── hero.mp4            ← wideo hero (15s, 1.7 MB)
```
