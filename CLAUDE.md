# CLAUDE.md

Wskazówki dla Claude Code (i innych agentów) pracujących w tym repozytorium.
Pełny plan projektu: dokument „Plan: aplikacja do tworzenia CV pod oferty z maila”.

## Czym jest ta aplikacja

Lokalna aplikacja Dominika: na żądanie pobiera oferty pracy z Gmaila i do każdej
przypisuje jedno, najlepiej pasujące CV z biblioteki gotowych CV (robionych ręcznie).
W panelu Dominik decyduje, które oferty zostawić lub usunąć, na które aplikuje, i może
zmienić przypisane CV przyciskiem. Nic nie jest hostowane ani nie działa w tle; dane
zostają na dysku.

Przepływ: mail → adapter portalu → strona oferty → ekstrakcja → filtr trafności →
dobór CV z biblioteki (skrypt, `cv_library.py`) → panel.

**Aplikacja nie tworzy ani nie edytuje CV przez AI** (generator, walidator i pętla
poprawek zostały usunięte). Nie dodawaj ich z powrotem bez prośby Dominika. Nowe CV
Dominik robi sam i wrzuca do `CV_APP_CV_LIBRARY_DIR`.

Poza zakresem v1: wysyłanie aplikacji, harmonogram w tle, hosting, wielu użytkowników,
list motywacyjny.

## Stack

- Python 3.12+, zarządzanie przez `uv` (`uv sync`, `uv run ...`), układ `src/cv_app/`.
- FastAPI + uvicorn, panel w karcie przeglądarki; serwer **tylko na 127.0.0.1**
  (walidator w `config.py` odrzuca inne hosty, nie obchodź go).
- Panel: szablony Jinja2 w `src/cv_app/templates/`, CSS w `static/`; bez frameworka JS.
- Baza: SQLite przez SQLModel (`models.py`: `Offer`, `CV`). Klucz deduplikacji oferty
  to para `(source, external_id)`, np. `("pracuj", "1005236889")`.
- PDF: Jinja2 + Playwright (Chromium), szablon w `templates/cv/` (PL i EN); używany
  tylko do zrobienia PDF z CV z biblioteki, które ma samo źródło `.json`.
- AI: **Claude Code w trybie nieinteraktywnym (`claude -p`)** na koncie claude.ai
  Dominika, nie API Anthropic (brak klucza), tylko do odczytu wymagań ze strony oferty
  (`offer_ai_extraction`). Całe wywołanie schowane za jedną funkcją
  `run_claude(prompt, schema)`. W testach zawsze atrapa, nigdy prawdziwe wywołanie.
- Gmail API z zakresem `gmail.readonly` (OAuth „Desktop app”).

## Komendy

```bash
uv sync                      # instalacja zależności
uv run cv-app                # start panelu (otwiera przeglądarkę)
uv run cv-app --no-browser   # bez otwierania przeglądarki
uv run cv-app --reload       # przeładowanie panelu po zmianie kodu/szablonów
                             # zamykanie panelu: q + Enter, Ctrl+D lub Ctrl+C
uv run cv-app --gmail-check  # logowanie do Gmaila i podgląd ofert (bez panelu)
uv run cv-app --offers-check # Gmail → filtr i deduplikacja → strony ofert → baza
uv run cv-app --cv-match     # dobór CV z biblioteki od nowa dla wszystkich ofert
uv run playwright install chromium   # raz: przeglądarka do PDF
uv run pytest                # testy
uv run ruff check . && uv run ruff format .
```

Każda zmiana kończy się zielonymi testami i czystym `ruff check` / `ruff format --check`
(to samo sprawdza CI w `.github/workflows/ci.yml`).

## Ustawienia i sekrety

- Ustawienia w `src/cv_app/config.py` (`Settings`, pydantic-settings): zmienne
  `CV_APP_*` i plik `.env` (wzór: `.env.example`). Nowe ustawienie dodawaj tam i do
  `.env.example`, nie twardo w kodzie.
- **Repozytorium jest publiczne.** Nigdy nie commituj ani nie wypisuj w logach:
  `credentials.json`, `token.json`, `client_secret*.json`, `.env`, bazy `*.db`,
  plików `.eml`, folderu `profil/`. Wszystkie są w `.gitignore`; nie usuwaj tych wpisów.
- Aplikacja zna tylko **ścieżki** do sekretów:
  `CV_APP_GMAIL_CREDENTIALS_PATH` (domyślnie `~/.config/cv-app/credentials.json`) i
  `CV_APP_GMAIL_TOKEN_PATH` (domyślnie `~/.local/share/cv-app/token.json`).
  Nie proś Dominika o wklejenie ich treści; panel pokazuje tylko, czy plik istnieje.
- Dane osobowe do AI: wysyłaj tylko potrzebne pola. Telefon, e-mail i adres są
  wstawiane lokalnie przy renderze, nie trafiają do promptu.

## Profil (źródło prawdy)

- Pliki `O mnie.md` i `Projekty.md` w `CV_APP_NOTES_DIR` (domyślnie `./profil`, lokalnie
  u Dominika `~/Projects/cv-design-automate/profil/`). Aplikacja czyta je przy każdym
  uruchomieniu; nie twórz drugiej kopii danych profilu.
- Parsowanie jest deterministyczne (bez AI): `## Nazwa` w `Projekty.md` to projekt,
  pola `**Link:**`, `**Produkcyjnie:**`, `**Na CV jako:**`, `**Stack:**`,
  `**Punkty do CV:**`; tabela „Jak dobierać projekty pod ofertę” to priorytety;
  `### Wariant ...` w `O mnie.md` to warianty podsumowania; `## Umiejętności` to pula
  umiejętności; callouty `> [!important]` to twarde reguły.
- Testy parsera na prawdziwych plikach muszą się pomijać (`pytest.skip`), gdy plików
  nie ma, bo nie ma ich w repozytorium ani w CI. Fikstury testowe twórz jako krótkie,
  zmyślone pliki o tym samym formacie.

## Twarde reguły treści CV

CV robi Dominik ręcznie, więc za treść odpowiada on; aplikacja jej nie sprawdza ani nie
zmienia. Reguły z calloutów `[!important]` (Azure nigdy w CV, angielski B1 bez
„płynny”, dopiski „podstawy”/„teoria”, AI-asysta przy Omega Faktury, PapuTrain,
web_page_cv itd.) zostają w profilu jako notatki dla niego. Kod używa z nich tylko:

- technologii z dopiskiem „nigdy nie wpisywać do CV” (np. Azure): nie liczą się do
  pokrycia oferty przy doborze CV (`forbidden_technologies` w `cv_library.py`),
- linków: przy renderze PDF z samego `.json` przy projektach zostają tylko repozytoria
  (GitHub/GitLab), a domena `vh.net.pl` jest usuwana z całego CV, także z kontaktu
  (`links.py`, ustawienia `cv_link_*_domains`).

## Biblioteka CV i dobór

- `CV_APP_CV_LIBRARY_DIR` (domyślnie `./cv`, w `.gitignore`): podfoldery per stanowisko
  (`cv/DevOps/`, `cv/Helpdesk/`), pliki PDF, opcjonalnie źródło o tej samej nazwie
  (`.json` z blokami CV z `cv_blocks.py` albo `.md`/`.txt`).
- Dobór jest deterministyczny (`cv_library.py`): pokrycie technologii z oferty (tagi
  z portalu + technologie z profilu, które padają w ofercie) + premia za podfolder
  pasujący do kategorii oferty. Skrypt zapisuje w `Offer.cv_key` / `cv_score` jedno
  najlepsze CV; wybór ręczny w panelu ustawia `cv_manual` i ponowny dobór go nie zmienia.
- Panel przy ofercie: „Otwórz CV”, „Zmień CV” (lista z biblioteki od najlepszego),
  „Aplikuję” (status `applied`), „Usuń” (status `hidden`, deduplikacja pamięta).

## CV: szablon i bloki

- Szablon w `templates/cv/` służy tylko do zrobienia PDF z CV, które w bibliotece ma
  samo źródło `.json`. Wygląd jak CV „Administrator systemów Linux”: jedna strona A4,
  ciemny lewy pasek, jasna prawa kolumna, klauzula RODO w stopce (PL i EN).

## Oferty i portale

- Adapter per portal w osobnym module; start: Pracuj.pl
  (`jobalert@wysylka.pracuj.pl`, mail tylko HTML, kilka ofert w jednym mailu, numer
  oferty z linku `oferta,<numer>`, parametr `sendid` odcinać). Dalej JustJoin.it
  (`no-reply@justjoin.it`, numer = slug z `/job-offer/<slug>`), No Fluff Jobs
  (`notifications@nofluffjobs.com`, linki przez tracker `mail-link.nofluffjobs.com/click/`
  z adresem w base64 w ścieżce, numer = slug z `/job/<slug>`) i theprotocol.it
  (`jobalert@mailing.theprotocol.it`, numer = uuid z `,oferta,<uuid>`). Wspólne
  narzędzia (odpakowanie trackerów, czyszczenie adresów) w `portals/common.py`.
- Tryb pracy (`Offer.work_modes`: `office` / `hybrid` / `remote`, może być kilka;
  „office” = stacjonarny) czyta `work_mode.py` ze strony oferty, a gdy jej nie ma,
  z maila. Panel pokazuje go przy ofercie i filtruje listę po trybie.
- Ta sama oferta z kilku portali: deduplikacja po tytule i firmie (bez dopisków o płci
  i form prawnych), pierwsza zapisana wygrywa.
- Pobieranie stron ofert: wolno (1 strona / 2 s), z cache; gdy się nie uda, oferta
  z danymi z maila i flagą `incomplete`.
- Ekstrakcja bez AI ma dwa poziomy: nagłówki HTML i sekcje `data-test`, a gdy brak
  wymagań lub obowiązków, nagłówki pisane akapitem po słowach kluczowych
  (`_HEADING_*` w `offer_page.py`; nowe frazy dopisuj tam). `backfill_incomplete` przy
  starcie panelu ponownie czyta zapisane strony niepełnych ofert.
- Oferta niepełna (brak wymagań i obowiązków): `page_digest` w `offer_page.py` zapisuje
  do `Offer.description` oczyszczoną treść strony (bez AI); panel pokazuje przy każdej
  ofercie tekst „Do skopiowania” (`offer_brief.py`, też `GET /api/offers/<id>/brief`).
- Maile zawierają oferty z wyszukiwań ustawionych przez Dominika w portalach, więc są
  już przefiltrowane. Bierzemy tylko nowe oferty z tych wyszukiwań; sekcje polecanych
  ofert (np. theprotocol „Inne oferty wybrane dla Ciebie”, linki z `sug=`) pomijamy.
- Filtr trafności przed pobieraniem stron jest lekki: odrzuca tylko słowa poziomu
  (senior, lead, manager…) i
  wymagane języki inne niż polski i angielski („with German”, „z językiem niemieckim”;
  lista w `relevance_exclude_languages`); Azure w ofercie jej nie odrzuca (bywa „mile widziane”,
  reguła „nigdy w CV” dotyczy tylko treści CV). Kategorie
  (administrator IT, DevOps, helpdesk, backend z Pythonem, AI/ML) to etykiety, oferta
  bez kategorii też przechodzi. Odrzucone trafiają do osobnej sekcji.

## Konwencje

- Kod, nazwy i komentarze techniczne po angielsku lub polsku jak w otoczeniu; teksty
  w panelu i komunikaty dla użytkownika po polsku.
- Testy nie mogą zależeć od sieci, Gmaila, `claude` ani plików z `profil/`.
  Używaj `tmp_path` i fikstur z `tests/conftest.py` (izolują `CV_APP_*` i `.env`).
- Jedno zadanie z planu = jedna gałąź i jeden PR, zakończony testami.

## Zadania (fale)

Zadania z tej samej fali można robić równolegle.

| Nr | Fala | Zadanie | Zależy od |
| --- | --- | --- | --- |
| 1 | 1 | Szkielet: uv, FastAPI, ustawienia, SQLite (Offer, CV), pytest, ruff | — |
| 2 | 2 | Parser profilu (O mnie.md, Projekty.md → Pydantic, reguły `[!important]`) | 1 |
| 3 | 2 | Szablon CV HTML/CSS (Jinja2), schemat bloków, PL/EN, render PDF | 1 |
| 5 | 2 | Klient Claude Code: `run_claude(prompt, schema)`, timeout, ponowienia, atrapa | 1 |
| 9 | 2 | Adapter Pracuj.pl: HTML maila → oferty (13 ofert z maila z 24.11) | 1 |
| 8 | 2 | Gmail: OAuth readonly, pobieranie od ostatniej synchronizacji | 1 |
| 4 | 3 | Pomiar dopasowania do strony (Playwright) | 3 |
| 6 | 3 | Generator bloków: wariant, projekty, prompt z limitami i regułami | 2, 3, 5 |
| 10 | 3 | Strona oferty: pobranie, ekstrakcja, cache, tempo | 5, 9 |
| 11 | 3 | Filtr trafności i deduplikacja | 2, 9 |
| 7 | 4 | Walidator reguł i pętla poprawek | 2, 4, 6 |
| 12 | 4 | Panel Oferty | 8, 10, 11 |
| 13 | 5 | Panel Gotowe CV i Ustawienia, zapis do folderu | 7, 12 |
| 14 | 5 | Test końcowy i README instalacji | wszystkie |
