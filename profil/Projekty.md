# Projekty — master-opisy do CV

> [!info] Z każdego projektu wybieramy 1-3 punkty pod konkretną ofertę. Nie wrzucamy wszystkiego naraz — CV ma mieć max 1 stronę.

> [!important] W CV nie pokazujemy dat przy projektach.

## Jak dobierać projekty pod ofertę

| Oferta na | Priorytetowe projekty |
| --- | --- |
| Administrator IT / Linux | Omega Faktury, YTLottery, terraform-3tier |
| DevOps / Cloud | terraform-3tier, Omega Faktury, YTLottery |
| Python Developer | YTLottery, AI-MailOrganizer, Omega Faktury, PapuTrain, DevLog, airport-2 |
| Helpdesk / Wsparcie IT | Omega Faktury (monitoring, runbook), YTLottery (Linux, logi), client-server (sieci) |
| AI / Automatyzacje | Omega Faktury, AI-MailOrganizer, PapuTrain, DevLog |
| Pokaż "fundamenty" | client-server (C, sieci) |

> [!note] Rezerwowe: airport-2, rest-api-airport (lepiej jako jeden punkt przy airport-2), web_page_cv (głównie jako link w nagłówku).

---

## YTLottery — loterie na livestreamach YouTube

**Link:** https://github.com/DomienGit/YTLottery | **Produkcyjnie:** ytlottery.pl | **Na CV jako:** YT Live Tool

> [!important] Aplikacja jest wdrożona publicznie, ale korzystam z niej tylko ja. Nie pisać o użytkownikach, ruchu ani liczbach użycia.

Aplikacja webowa do przeprowadzania losowań na żywo podczas streamów na YouTube — zbiera uczestników z czatu na żywo i losuje zwycięzców z animacją "jednorękiego bandyty".

**Stack:** Python, FastAPI, JavaScript, GSAP, SQLAlchemy, Docker, Nginx, systemd, GitHub Actions, pytest

**Punkty do CV:**
- Zaprojektowałem i wdrożyłem publicznie dostępną aplikację webową (ytlottery.pl) do losowań na livestreamach YouTube
- Backend w FastAPI zbiera uczestników z czatu na żywo z filtrowaniem po słowach kluczowych
- Wdrożenie na własnym serwerze Linux VPS: Docker, Nginx jako reverse proxy z SSL/TLS, automatyzacja restartów przez systemd
- Skrypty Bash do monitorowania uptime'u i inspekcji logów; warstwa bazodanowa przez SQLAlchemy
- Pipeline CI/CD (GitHub Actions) z testami automatycznymi

**Dlaczego mocny:** pełny cykl (kod → testy → CI/CD → deploy) na własnym serwerze Linux.

---

## AI-MailOrganizer — mail → wydarzenie w kalendarzu (agent AI)

**Link:** https://github.com/DomienGit/AI-MailOrganizer | **Na CV jako:** AI-MailOrganizer

Automatyzacja: pilnuje skrzynki przez IMAP, przepuszcza maile z zaufanych adresów przez agenta OpenAI, który ekstrahuje dane wydarzenia, i tworzy je w Google Calendar. Potwierdzenie wraca mailem przez SMTP.

**Stack:** Python 3.12, OpenAI API, Google Calendar API (OAuth 2.0), FastAPI, Pydantic, IMAP/SMTP, pytest

**Punkty do CV:**
- Zbudowałem automatyzację mail → kalendarz: agent OpenAI ekstrahuje dane wydarzeń z maili, a aplikacja tworzy je w Google Calendar przez OAuth 2.0
- REST API (FastAPI) do zarządzania whitelisted nadawcami w czasie rzeczywistym
- Rygorystyczna walidacja danych przez Pydantic, warstwa obsługi błędów, sekrety w zmiennych środowiskowych
- Testy jednostkowe w pytest

**Dlaczego mocny:** integracja trzech systemów (mail, LLM, kalendarz) + bezpieczeństwo sekretów. Świetny na oferty Python i "AI-friendly".

---

## Omega Faktury — AI-owy odczyt i walidacja faktur dla biura rachunkowego

**Link:** https://github.com/DomienGit/omega-invoce-pipeline | **Produkcyjnie:** omega-faktury.duckdns.org:8443 | **Na CV jako:** Omega Faktury

> [!note] Nazwa repozytorium ma literówkę ("invoce"). Link zostaje taki, jak jest, dopóki repo nie zmieni nazwy.

> [!important] Projekt powstał w dużej mierze przy użyciu narzędzi AI. Na CV nie twierdzić, że kod jest pisany ręcznie; AI-asystę podawać wprost (jak przy web_page_cv), bo to dowód umiejętności pracy z AI. Potwierdzone 2026-11-17.

System dla biura rachunkowego (symulowany klient "Omega" z projektu Wdrożenia AI w MŚP): księgowa wgrywa PDF-y faktur w panelu webowym, model Gemini odczytuje dane z obrazu pierwszej strony (numer, NIP-y, daty, kwoty, pozycje), system waliduje je regułami księgowymi, a po zatwierdzeniu przez człowieka eksportuje XML (pod import do Comarch Optima) razem z kopiami PDF-ów. Rozwijany od października do listopada 2026.

**Stack:** Python 3.12, Flask, Gemini API, PyMuPDF, SQLite, Docker Compose, Caddy (TLS Let's Encrypt, DNS-01), GitHub Actions, Healthchecks.io, pytest

**Punkty do CV:**
- Zbudowałem z aktywnym wykorzystaniem narzędzi AI system odczytu faktur PDF przez model wizyjny (Gemini, sztywny schemat JSON, temperature=0) z walidacją reguł księgowych: suma kontrolna NIP, netto + VAT = brutto, daty, wykrywanie duplikatów
- Zmierzona skuteczność na zbiorze testowym 20 faktur (w tym 8 z celowymi defektami: obrót, słaby skan, brak NIP-u): 98,4% poprawnie odczytanych pól
- Panel webowy (Flask) z workflow zatwierdzania przez człowieka i eksportem XML; SQLite jako baza i kolejka przetwarzania odporna na restarty i błędy API
- Wdrożenie na VPS: Docker Compose, Caddy jako reverse proxy z certyfikatem Let's Encrypt (DNS-01), kontener bez roota, sekrety w `.env`
- CI/CD w GitHub Actions: testy (~80 testów pytest), build obrazu ze sprawdzeniem `/healthz`, deploy przez SSH ze zweryfikowanym kluczem hosta
- Monitoring: sonda co 15 minut + dzienny raport z alertami progowymi (Healthchecks.io, alerty e-mail), RUNBOOK z procedurami reakcji
- Bezpieczeństwo: logowanie z hashami scrypt, limit prób logowania, nagłówki CSP/HSTS, HTTPS end-to-end

**Dlaczego mocny:** pełny cykl jak w prawdziwym wdrożeniu (problem biznesowy → AI → walidacja → człowiek w pętli → deploy → monitoring → runbook) i konkretna, zmierzona metryka. Pasuje zarówno na Python (Flask, LLM, testy), jak i na DevOps (Docker, CI/CD, TLS, monitoring).

---

## PapuTrain — aplikacja treningowa (PWA) z planem generowanym przez AI

**Link:** https://github.com/DomienGit/PapuTrain | **Produkcyjnie:** paputrain.duckdns.org | **Na CV jako:** PapuTrain

> [!important] Kod pisany w dużej mierze przez AI (Claude Code); ja projektowałem produkt, wymagania i decyzje (rola "architekta" w PLAN.md). Na CV podawać AI-asystę wprost, jak przy Omega Faktury i web_page_cv.

Webowa aplikacja na telefon (PWA, zainstalowana i używana na co dzień): Gemini generuje tygodniowy plan treningowy na podstawie profilu, sprzętu, preferencji partii mięśniowych i historii poprzedniego tygodnia (oceny ćwiczeń, faktycznie wykonane serie i kilogramy). Plan jest szkicem do edycji ręcznej albo przez prośbę do AI, a po zatwierdzeniu treningi się odhacza i ocenia. Do tego stoper z okrążeniami i historia planów. Od listopada 2026 obsługuje wiele kont z odizolowanymi danymi. Rozwijany 2–12 listopada 2026.

**Stack:** Python 3.12, FastAPI, SQLModel, SQLite, React + Vite, Tailwind CSS, Gemini API, JWT + bcrypt, slowapi, Docker Compose, Caddy, Nginx, GitHub Actions

**Punkty do CV:**
- Zaprojektowałem i wdrożyłem z wykorzystaniem narzędzi AI aplikację PWA (FastAPI + React), w której Gemini generuje tygodniowy plan treningowy na podstawie profilu, sprzętu i historii wykonania
- Integracja z LLM: walidacja odpowiedzi JSON, fallback między modelami przy wyczerpaniu limitu i ponowienia przy przeciążeniu API
- Wdrożenie na VPS: 3 kontenery (backend, frontend na Nginx, Caddy z automatycznym TLS Let's Encrypt), kontener backendu bez roota, sekrety tylko w `.env` na serwerze
- Auto-deploy w GitHub Actions po pushu na main: rsync, przebudowa kontenerów, smoke test API
- Bezpieczeństwo: logowanie JWT + bcrypt, rate limiting logowań (slowapi), nagłówki HSTS/nosniff/X-Frame-Options, wyłączona publiczna dokumentacja API

**Dlaczego mocny:** prawdziwe narzędzie używane codziennie, pełny stack (backend + frontend + AI + deploy) i iteracyjny rozwój według spisanych wymagań (PLAN.md). Słabszy punkt: brak testów automatycznych, więc w CI jest tylko smoke test po deployu.

---

## DevLog — dziennik developera z auto-tagowaniem NLP

**Link:** https://gitlab.com/Domien023/devlog | **Na CV jako:** DevLog

Dziennik dla programistów: automatyczne tagowanie wpisów przez NLP + statystyki tagów, żeby śledzić postępy pracy. Całość w Docker Compose.

**Stack:** FastAPI, spaCy (NLP), PostgreSQL, Docker Compose

**Punkty do CV:**
- Zbudowałem aplikację journalingową z automatycznym tagowaniem wpisów przez NLP (spaCy) i statystykami tagów
- Proste API (POST /entries, GET /entries, GET /stats) na FastAPI, dane w PostgreSQL, wdrożenie jednym `docker compose up`

**Kiedy używać:** oferty Python / AI jako uzupełniający projekt.

---

## airport-2 — symulacja lotniska 2D w czasie rzeczywistym

**Link:** https://github.com/DomienGit/airport2 | **Na CV jako:** airport-2

Symulacja lotniska z grafiką 2D: starty, lądowania, strefy oczekiwania. Loty, raporty i kolizje logowane do bazy. Symulacją można sterować zdalnie po TCP.

**Stack:** Python, Pygame, PostgreSQL (psycopg2), TCP, wielowątkowość

**Punkty do CV:**
- Zbudowałem symulację 2D w czasie rzeczywistym z logowaniem lotów i kolizji do PostgreSQL (connection pooling)
- Serwer TCP w osobnym wątku do zdalnego sterowania symulacją
- Wielowątkowa architektura: grafika, sieć i baza danych równolegle
- REST API do sterowania symulacją i pobierania danych historycznych z PostgreSQL (osobne repo: rest-api-airport)

**Dlaczego mocny:** równoległość, sieć, baza — pokazuje, że ogarniasz systemy, nie tylko skrypty.

---

## rest-api-airport — REST API do sterowania symulacją

**Link:** https://gitlab.com/Domien023/rest-api-airport

> [!important] Na CV nie jako osobny projekt, tylko jako punkt przy airport-2.

REST API kontrolujące symulację lotniska: start/pauza/wznowienie/zamknięcie, licznik samolotów w powietrzu, historia lądowań i kolizji.

**Stack:** Python 3.12, PostgreSQL, REST

---

## terraform-3tier — infrastruktura 3-tier jako kod

**Link:** https://github.com/DomienGit/terraform-3tier | **Na CV jako:** terraform-3tier

> [!important] Architektura jest wzorowana na gotowym projekcie z internetu, odtworzonym na własnym koncie AWS (repo AWS-project-01). Na CV mówić o tym wprost, np. "odtworzyłem", "na podstawie gotowego projektu". Na CV zawsze jako JEDEN projekt, bez AWS-project-01. Potwierdzone 2026-11-25.

**Stack:** AWS, Terraform, AWS CLI, Linux, Nginx, RDS, CloudWatch, S3

**Punkty do CV:**
- Na podstawie gotowego projektu odtworzyłem na własnym koncie AWS architekturę 3-warstwową (VPC, Transit Gateway, NLB, Auto Scaling, RDS): najpierw ręcznie przez AWS CLI, potem całość jako kod w Terraformie
- Obrazy Golden AMI, bezpieczny dostęp przez Bastion Host i SSM, metryki i alerty CloudWatch z archiwizacją logów w S3

**Dlaczego mocny:** na oferty DevOps to projekt nr 1 — konkretne usługi AWS, nie ogólniki. Warto dodać README z diagramem architektury.

---

## client-server — aplikacja klient-serwer w C

**Link:** https://gitlab.com/Domien023/client-server | **Na CV jako:** client-server

**Stack:** C, gniazda (sockets)

Aplikacja stworzona podczas nauki programowania — wymiana informacji między klientem a serwerem przez gniazda.

**Punkty do CV:**
- Zaimplementowałem komunikację klient–serwer na gniazdach w C — fundamenty programowania sieciowego

**Dlaczego warto:** rzadkość na junior-CV — pokazuje zrozumienie warstwy sieciowej "od dołu".

---

## AWS-project-01 — źródło komend dla terraform-3tier (nie używać osobno)

**Link:** https://github.com/DomienGit/AWS-project-01

To samo wdrożenie co terraform-3tier: gotowy projekt z internetu odtworzony na własnym koncie AWS — najpierw ręcznie komendami (AWS CLI), potem w Terraformie.

> [!important] Nigdy nie wpisywać do CV osobno. Patrz terraform-3tier.

---

## web_page_cv — strona-CV

**Link:** https://github.com/DomienGit/web_page_cv | **Produkcyjnie:** vh13650.vh.net.pl

> [!important] Budowana z pomocą narzędzi AI. Na CV nie twierdzić "ręcznie pisana/samodzielnie napisana"; AI-asystę podawać wprost (potwierdzone 2026-09-19), bo to dowód umiejętności wykorzystywania AI.

Własna strona z portfolio (HTML/CSS/JS, bez frameworków).

**Punkty do CV:**
- Strona zbudowana i opublikowana z aktywnym wykorzystaniem narzędzi AI
- Praca z wygenerowanym kodem HTML/CSS: weryfikacja, edycja i utrzymanie
- Hosting i utrzymanie na własnym serwerze VPS

**Kiedy używać:** głównie jako link w nagłówku CV; jako osobny projekt na oferty wymagające HTML/CSS lub umiejętności AI.
