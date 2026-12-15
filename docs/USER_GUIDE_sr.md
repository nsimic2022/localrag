# LocalRAG – uputstvo za korišćenje

Srpska verzija korisničkog uputstva. Primeri pretpostavljaju da je projekat u `C:\LocalRAG`.

## 1. Šta je sistem

Sistem od stotina knjiga po oblasti (Python, Linux, AI…) pravi pretraživu bazu, jednu enciklopediju bez duplikata i Anki kartice za učenje. Sve radi lokalno, a LLM (npr. Qwen preko Jan-a, llama.cpp, vLLM ili Ollama) pomaže kod popravke koda, pisanja strana i kartica.

1. **Konverzija** – PDF, EPUB, TXT, HTML, `.py`, `.sh` i `.ipynb` postaju Markdown (`.md`), uz OCR za skenirane strane.
2. **Sređivanje** – izbacuju se zaglavlja, indeks i sadržaj; kod ide u blokove i proverava se.
3. **RAG baza** – svi `.md` se seku na delove i ubacuju u vektorsku bazu (model multilingual-e5-large, radi i za srpski).
4. **Enciklopedija** – za svaku temu Qwen spaja odlomke iz svih knjiga u jednu stranu; primeri koda se stvarno pokreću.
5. **Učenje** – izvoz oblasti u jedan fajl i Anki kartice (kod kao slika).

Sve se pokreće iz **kontrolnog panela** u njegovom prozoru (dupli klik na prečicu `LocalRAG` u folderu projekta ili na Desktop-u). Iste komande rade i iz PowerShell-a. Detaljno tehničko uputstvo na engleskom je u fajlu `GUIDE.md` u folderu projekta.

## 2. Zahtevi

Potreban je Windows računar sa najmanje 16 GB RAM-a (preporučeno 32 GB) i pristup nekom LLM serveru kompatibilnom sa OpenAI API-jem. Grafička karta nije potrebna; embedding radi na procesoru.

### Hardver

| Deo | Minimum | Testirano na |
| --- | --- | --- |
| Procesor | 8 jezgara | Intel Core Ultra 9 185H (16 jezgara / 22 niti) |
| RAM | 16 GB | 31,4 GB |
| Disk | 60 GB slobodno za RAG bazu, knjige i slike | SSD |
| Grafička | nije potrebna | Intel Arc (embedding ide na CPU) |

Skripte same staju kad na disku ostane manje od 8 GB (`MIN_FREE_GB`).

### Programi

| Program | Za šta | Gde se nabavlja |
| --- | --- | --- |
| Python 3.12+ | sve skripte i panel | python.org (uključi „Add to PATH“) |
| Tesseract OCR | skenirane strane, slike sa kodom | github.com/UB-Mannheim/tesseract/wiki, folder `C:\Program Files\Tesseract-OCR\` |
| Node.js (portabilni ZIP) | RAG baza (`npx mcp-local-rag`) | nodejs.org → Standalone Binary (.zip), raspakuj u `C:\Users\<ime>\nodejs\` |
| Jan | chat sa Qwen-om i pretraga knjiga | jan.ai |
| Docker Desktop (opciono) | bezbedno pokretanje primera koda | docker.com |
| Anki (opciono) | učenje sa karticama | apps.ankiweb.net |
| LLM server | bilo koji OpenAI-kompatibilan (`/v1/chat/completions`) | Jan, llama.cpp, vLLM, Ollama |

### Python paketi (`requirements.txt`)

| Paket | Za šta |
| --- | --- |
| `mcp` | veza sa Janom (MCP serveri) |
| `pymupdf` | čitanje PDF-a, slike iz PDF-a |
| `ebooklib`, `beautifulsoup4`, `markdownify` | EPUB i HTML u Markdown |
| `Pillow`, `pytesseract` | slike i OCR |
| `black` | PEP8 formatiranje koda |
| `genanki` | pravljenje Anki paketa (`.apkg`) |
| `pygments` | boje koda na slikama za Anki |

Instalacija svih paketa odjednom:

```powershell
py -m pip install -r requirements.txt
```

### Qwen server

Adresa se zadaje u `JAN_API_URL` (podrazumevano Jan: `http://127.0.0.1:1337/v1/chat/completions`), model u `JAN_MODEL` (prazno = automatski). Testirano sa `qwen3.6-35b-a3b`. Bez LLM-a radi sve osim popravke koda, enciklopedije i kartica.

## 3. Instalacija

Jedna skripta pripremi ceo računar i na kraju ispiše tačna podešavanja za Jan. Ništa ne briše i sme da se pokrene više puta.

1. Instaliraj Python, Tesseract i Node.js (tabela Programi u poglavlju 2).
2. U folderu MCP pokreni:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```
3. Skripta radi sledeće:
   - preimenuje stare srpske nazive foldera, ako ih nađe;
   - napravi foldere koji fale;
   - instalira Python pakete;
   - proveri Tesseract, Node.js i Docker;
   - trajno postavi `JAN_API_URL` i `JAN_MODEL`;
   - pokrene proveru obe skripte;
   - ispiše podešavanja za Jan.
4. **Zatvori i ponovo otvori PowerShell**, jer `setx` važi tek u novim prozorima.
5. Docker (opciono), jednom:

   ```powershell
   docker build -t knowledge-code docker_code
   ```
6. Provera:

   ```powershell
   py books_mcp_server.py --check
   py knowledge_mcp_server.py --check
   ```

   Sve stavke treba da budu ✅. Za LLM proveru server mora biti pokrenut.

Za knjige na srpskom dodaj Tesseract jezik `srp_latn.traineddata` u `C:\Program Files\Tesseract-OCR\tessdata\` (preuzima se sa github.com/tesseract-ocr/tessdata\_best, potreban admin).

## 4. Struktura foldera

Sve je u jednom folderu: `C:\LocalRAG`. Nove knjige idu u `Input_Books`, a sređeni tekst, enciklopedija i izvoz su u `Documents`.

| Folder / fajl | Šta je |
| --- | --- |
| `Input_Books\<oblast>\` | Ovde ubacuješ nove knjige i fajlove (PDF, EPUB, TXT, HTML, `.py`, `.sh`, `.ipynb`) |
| `Input_Done\` | Originali koji su već konvertovani (premeste se, ne brišu). Treba za dodavanje slika. |
| `Documents\<oblast>\*.md` | Sređene knjige, izvor za RAG bazu |
| `Documents\<oblast>\<knjiga>_images\` | Slike iz knjiga (dijagrami, grafikoni) |
| `Documents\_original_md.zip` | Originali `.md` pre sređivanja |
| `Documents\_conversion.log` | Log konverzije, sređivanja i ubacivanja u RAG |
| `Documents\_Knowledge\<oblast>\` | Enciklopedija: `000_Index.md`, strane `001_tema.md`, mapa tema `_topic_map.json`, stanje `_state.json` |
| `Documents\_Knowledge\<oblast>\_export\` | Izvoz: JSON, SQLite, sve u jednom `.md`, Anki paket `.apkg` |
| `RAG_DB\` | Vektorska baza. Ne menjaj ručno. |
| `Models\` | Keš embedding modela (sam se preuzme) |
| `Logs\` | Istorija panela i ceo ispis svakog posla (`Logs\jobs\`) |
| `Reports\` | Izveštaji: duplikati, odbijeni kod, poređenje modela |
| `app\` | Sve skripte, pravila Destilerije, Docker fajlovi (`app\docker_code\`), ikona i podešavanja panela |

| Skripta | Šta radi |
| --- | --- |
| prečica `LocalRAG`, `app\Start_Panel.bat`, `app\MCP_Panel.py` | Kontrolni panel u svom prozoru |
| `books_mcp_server.py` + `clean_md.py` | Konverzija, sređivanje, RAG, duplikati, slike |
| `knowledge_mcp_server.py` | Enciklopedija po oblastima + provera koda |
| `build_rag_db.py` | Pravljenje RAG baze od nule (može da se prekida i nastavlja) |
| `learn.py` | Izvoz oblasti i Anki kartice |
| `embedding_benchmark.py`, `rerank_qwen.py` | Merenje embedding modela, opcioni Qwen reranker |
| `install.ps1` | Priprema novog računara |
| `GUIDE.md`, `README.md` | Tehničko uputstvo (engleski) i kratak pregled |

## 5. Kontrolni panel

Dupli klik na prečicu `LocalRAG` otvara panel u posebnom prozoru (Edge/Chrome bez adresne trake) na `http://127.0.0.1:8765`; vidi se samo sa ovog računara. Crni prozor se otvara umanjen u traci: njegovo zatvaranje gasi panel i posao koji radi. Prečicu na Desktop-u pravi `app\install.ps1`.

**Gornji deo panela:**

- **System** – knjige koje čekaju, sređeni `.md`, LLM server, Docker, slobodan disk, auto-add u RAG. Krug 🟢 = u redu, 🟡 = treba pažnju, 🔴 = fali ili greška.
- **Knowledge base by domain** – jedan red po oblasti: broj knjiga, enciklopedija, urađene teme, nove knjige, primeri koda.
- **Next steps** – panel sam kaže šta je sledeće i zašto; „go →“ skoči do dugmeta.
- Desno je **ispis posla uživo**, sa dugmetom **■ Stop**. Urađeno ostaje, a sledeće pokretanje nastavlja.
- **Job history** – svaki posao sa celim ispisom.
- **⚙ Settings** – Qwen adresa i model, Docker, auto-add u RAG, folder baze, embedding model.

Radi samo jedan posao u isto vreme, da dva posla ne pišu u bazu odjednom. Dugmad označena **LLM** traže LLM server.

| Korak | Dugmad | Kada |
| --- | --- | --- |
| 1. New books | List books waiting · Convert new books · Move finished books to Input\_Done | Kad ubaciš nove knjige |
| 2. Duplicates | Find duplicates · Review duplicates side by side · Apply approved duplicates | Posle veće serije knjiga |
| 3. Clean up existing Markdown | Clean up existing Markdown · Add figures to older books · Rejected code report | Kad se pravila sređivanja poboljšaju; slike jednom pre pravljenja baze |
| 4. RAG database | What is missing in RAG · Add what is missing · Speed test · Build the RAG database | Pravljenje i dopuna baze |
| 5. Knowledge – encyclopedia | Status · Update encyclopedia · New topics · Write missing topics · Rewrite one topic · Re-test code · New topic map | Kad je baza gotova, posle novih knjiga |
| 6. Learn | Export + cards + Anki · Export · Make flash cards · Build the Anki package · Cards status | Kad je enciklopedija oblasti gotova |
| 7. Checks & tools | Provera konvertera i znanja · Docker test · Test embedding models · Build Docker image | Kad nešto ne radi ili posle prenosa |

**Pregled duplikata:** obe knjige se vide jedna pored druge (veličina, godina, izdanje, naslovi, početak i sredina teksta). Za svaki par biraš **Approve**, **Keep the red one instead** ili **Not a duplicate**, pa **Save decisions** i **Apply approved duplicates**. Premeste se samo odobrene kopije.

## 6. Redosled rada

Prvo se jednom pravi nova RAG baza, a posle toga se za svaku seriju novih knjiga ponavlja kratak ciklus.

### Jednom: nova baza (stanje 14. 12. 2026)

- [ ] U PowerShell-u: `py -m pip install genanki pygments` i `docker tag znanje-kod knowledge-code`
- [ ] Jan: nove putanje skripti, obrisati `INPUT_DIR`/`OUTPUT_DIR`, Local-Rag isključen (poglavlje 8)
- [ ] Korak 4: **Speed test** (10–30 min, prvi put preuzima model)
- [ ] ⚙ Settings: auto-add to RAG **off**
- [ ] Korak 1: **Convert new books** (oko 100 knjiga čeka) pa **Move finished books**
- [ ] Korak 2: duplikati za sve knjige odjednom (Find → Review → Apply)
- [ ] Vrati originalne PDF-ove koje imaš u `Input_Done\<oblast>\`, pa korak 3: **Add figures to older books**
- [ ] Korak 4: **Build the RAG database** (danima; može da se zaustavi i nastavi)
- [ ] ⚙ Settings: auto-add to RAG **on**; u Janu uključi Local-Rag
- [ ] Korak 5: Python → **Update encyclopedia**; ostale oblasti → **New topic map** pa **Write missing topics**
- [ ] Korak 6: **Export + cards + Anki** za svaku oblast

### Svaki put: nove knjige

1. Ubaci knjige u `Input_Books\<oblast>\`, pokreni LLM server.
2. Korak 1: **Convert new books** (konverzija, sređivanje i ubacivanje u RAG su automatski), pa **Move finished books**.
3. Korak 2: **Find duplicates** i pregled, ako je serija veća.
4. Korak 5: **Update encyclopedia** – Qwen nađe nove teme, doda ih u mapu i napiše nove i osvežene strane.
5. Korak 6: **Export + cards + Anki**, pa dvoklik na novi `.apkg` (postojeće kartice se ažuriraju, istorija učenja ostaje).

Dok traje dug posao: laptop ne sme u sleep (na punjaču Sleep = Never), ne pretražuj RAG u Janu, a napredak prati u panelu.

## 7. Komande iz PowerShell-a

Sve komande se pokreću iz foldera app (`cd C:\LocalRAG\app`). Ctrl+C zaustavlja posao; urađeno ostaje i sledeće pokretanje nastavlja.

### Knjige (`books_mcp_server.py`)

| Komanda | Šta radi |
| --- | --- |
| `py books_mcp_server.py --check` | Provera okruženja |
| `--pending` | Koje knjige čekaju konverziju |
| `--convert-all [--force]` | Konvertuje sve što fali (ili sve ponovo) |
| `--convert-single "deo imena"` | Jedna knjiga |
| `--move-done` | Gotove originale premesti u `Input_Done` |
| `--clean-existing [--domain Python] [--limit N] [--no-llm]` | Sredi `.md` koji nisu sređeni najnovijim pravilima (proverava sve knjige) |
| `--clean-file "Documents\Python\x.md" [--force]` | Jedan fajl |
| `--add-figures [--domain Python]` | Slike iz originalnih PDF-ova u starije `.md` |
| `--duplicates --domain Python` | Izveštaj i plan duplikata za sve knjige odjednom, i između oblasti (ništa ne pomera) |
| `--duplicates-apply` | Primeni odobrene duplikate |
| `--rag-missing` / `--rag-ingest-missing` | Šta fali u RAG bazi / ubaci to |
| `--rejected-report` | Kod koji Qwen nije popravio |
| `--vision-test`, `--describe-pending`, `--db-test`, `--exercises` | Slike vežbi (fitness) |

### RAG baza (`build_rag_db.py`)

| Komanda | Šta radi |
| --- | --- |
| `py build_rag_db.py --test` | Test brzine sa 2 knjige i procena trajanja i veličine |
| `py build_rag_db.py [--domain Python]` | Pravi bazu `RAG_DB` (nastavlja gde je stala) |

### Enciklopedija (`knowledge_mcp_server.py`)

| Komanda | Šta radi |
| --- | --- |
| `py knowledge_mcp_server.py --check` | RAG pretraga i Qwen |
| `--map Python --topics 120` | Nova mapa tema |
| `--topic Python asyncio [--force]` | Jedna tema |
| `--all Python [--limit 10] [--force]` | Sve teme koje fale (ili sve ponovo) |
| `--update Python` | Nove teme + pisanje novih i osveženih strana |
| `--new-topics Python [--apply]` | Isto u dva koraka |
| `--test-code Python [tema]` | Ponovo pokreni primere koda |
| `--status Python` | Stanje |
| `--probe Python "asyncio gather"` | Samo pretraga, bez Qwen-a |

### Učenje (`learn.py`)

| Komanda | Šta radi |
| --- | --- |
| `py learn.py --export Python` | JSON, SQLite i jedan `.md` u `_export\` |
| `py learn.py --cards Python [--force]` | Qwen piše kartice (samo promenjene strane) |
| `py learn.py --anki Python` | `_export\Python_cards.apkg` |
| `py learn.py --all Python` | Sve troje |
| `py learn.py --status Python` | Koliko strana ima kartice |

## 8. Podešavanja u Janu

U Janu (Settings → MCP Servers) postoje tri servera. Posle svake izmene skripte ili podešavanja prekidač servera isključi pa uključi.

| Server | Command | Arguments | Environment Variables |
| --- | --- | --- | --- |
| Books | `C:\Users\<ti>\AppData\Local\Programs\Python\Python3xx\python.exe` | `C:\LocalRAG\app\books_mcp_server.py` | `JAN_API_URL=http://127.0.0.1:1337/v1/chat/completions`, `JAN_MODEL=qwen3.6-35b-a3b` (obriši stare `INPUT_DIR` i `OUTPUT_DIR`) |
| Knowledge | isto kao Books | `C:\LocalRAG\app\knowledge_mcp_server.py` | isto kao Books |
| Local-Rag | `npx` | `-y`, `mcp-local-rag` | `BASE_DIR=C:\LocalRAG\Documents`, `DB_PATH=C:\LocalRAG\RAG_DB`, `CACHE_DIR=C:\LocalRAG\Models`, `MODEL_NAME=Xenova/multilingual-e5-large`, `RAG_DTYPE=q8` |

**Local-Rag drži isključen dok se nova baza ne napravi.** Za dodavanje i pretragu mora se koristiti isti model; baza pamti svoj model u `RAG_DB\_model.json`, a skripte odbijaju drugi.

**Qwen reranker (opciono, bolji redosled rezultata):** u Local-Rag dodaj

```text
RAG_RERANK_CMD=C:\Users\<ti>\AppData\Local\Programs\Python\Python3xx\python.exe C:\LocalRAG\app\rerank_qwen.py --query {query} --top {top}
RAG_RERANK_TIMEOUT_MS=30000
JAN_API_URL=http://127.0.0.1:1337/v1/chat/completions
JAN_MODEL=qwen3.6-35b-a3b
```

U uputstva asistenta u Janu dodaj: „Kad pretražuješ knjige, upit UVEK piši na engleskom, kratko i sa stručnim terminima.“

| Napišeš Qwen-u u Janu | Šta se desi |
| --- | --- |
| „pronađi u knjigama kako radi asyncio gather“ | Pretraga RAG baze |
| „koje knjige čekaju konverziju?“ | Spisak iz `Input_Books` |
| „konvertuj sve knjige“ / „status konverzije“ | Konverzija u pozadini |
| „pročitaj temu decorators iz Python-a“ | Strana enciklopedije |
| „status enciklopedije za Python“ | Stanje tema |

## 9. Enciklopedija, izvoz i Anki kartice

Za svaku oblast nastaje jedna strana po temi, spojena iz svih knjiga, a iz nje izvoz u jedan fajl i Anki kartice. Python ima 138 gotovih tema (pisane pre pravila o novijim izdanjima i slikama).

### Kako nastaje strana

1. Mapu tema pravi Qwen iz naslova poglavlja svih knjiga. Mapa (`_topic_map.json`) može ručno da se menja.
2. Za svaku temu RAG pretraga skupi odlomke iz svih knjiga; isti tekst iz više knjiga ostaje jednom.
3. Qwen napiše stranu samo iz odlomaka; svaka tvrdnja ima izvor `[K3]`, na dnu je spisak knjiga.
4. Primeri koda se stvarno pokreću. Ako primer padne, Qwen ga minimalno popravi (do 2 pokušaja); ispod svakog primera je oznaka da li radi.

**Novije ima prednost:** svaka knjiga dobija godinu i izdanje, npr. `[K3] Fluent Python (2022, 2. ed.)`. Kad se izvori ne slažu, pobeđuje najnoviji izvor i aktuelna verzija jezika ili alata. Zastarelo (Python 2, ukinute funkcije) ide samo u sekciju **Outdated approaches**, sa onim što ga zamenjuje.

**Slike:** Qwen na stranu stavi najviše 3 slike iz knjiga koje stvarno pomažu (dijagrami, grafikoni).

### Izvoz (`_export\`)

| Fajl | Šta sadrži |
| --- | --- |
| `Python_knowledge.json` | Sve teme: sekcije, primeri koda sa rezultatom provere, slike, izvori |
| `Python_knowledge.db` | Isto kao SQLite baza, sa tabelom `search` za pretragu celog teksta |
| `Python_all.md` | Cela enciklopedija u jednom fajlu, po redu mape |
| `images\` | Slike koje strane koriste |
| `Python_cards.apkg` | Anki paket |

### Anki kartice

Qwen piše oko 12 kartica po strani, samo iz te strane, jedna činjenica po kartici:

| Vrsta | Lice | Poleđina |
| --- | --- | --- |
| Pitanje i odgovor | „Kako da vidim detalje samog direktorijuma?“ | slika `$ ls -ld <folder>` + jedan red objašnjenja |
| Popuni prazninu | „`list.sort()` sortira \_\_\_ i vraća \_\_\_“ | „na mestu“, „None“ |
| Šta ovaj kod ispisuje | slika koda | slika stvarnog ispisa pokrenutog primera |

Sav kod na karticama je **slika** u stilu terminala, sa bojama po jeziku, pa je uvek pravilno formatiran i na telefonu. Kod je sačuvan i kao skriveni tekst, pa ga Anki pretraga nalazi.

Uvoz: dvoklik na `.apkg` (ili Anki → File → Import). Špilovi su `Knowledge::<oblast>::<sekcija>`. Ponovni uvoz novijeg paketa ažurira kartice i čuva istoriju učenja. Na telefon idu preko AnkiWeb sinhronizacije.

Podešavanja: `LEARN_CARDS_PER_PAGE` (12), `LEARN_LANGUAGE`, `LEARN_IMAGE_FORMAT` (`png` ili `jpg`), `LEARN_CODE_STYLE` (npr. `one-dark`, `github-dark`, svetla `vs`), `LEARN_CODE_FONT_PX` (20).

## 10. Prenos na drugi računar

Kopira se ceo folder projekta, najbolje na istu putanju (npr. `C:\LocalRAG`). Programi se ne kopiraju, nego ih instalira `install.ps1`.

### Šta se kopira

| Folder | Kopirati? | Napomena |
| --- | --- | --- |
| Skripte (`*.py`, `*.bat`, `install.ps1`, `requirements.txt`, `GUIDE.md`) | da | mali |
| `Documents\` (knjige, slike, `_Knowledge`, `_original_md.zip`) | da | sve sređeno znanje |
| `RAG_DB\` | da, ili napravi ponovo | najveći folder; vidi napomenu o putanjama |
| `docker_code\` | da | za Docker sliku |
| `panel_settings.json` | da | podešavanja panela |
| `Input_Books\` | da, ako ima knjiga koje čekaju |  |
| `Input_Done\` | po želji | originali; trebaju samo za dodavanje slika |
| `Models\` | ne mora | sam se preuzme pri prvom pokretanju (treba internet) |
| `Logs\`, `Reports\` | ne mora | izbačene kopije i izveštaji |

### Koraci

1. Zatvori panel i Jan (da niko ne piše u bazu), pa kopiraj folder projekta (spoljni disk ili mreža).
2. Na novom računaru instaliraj Python, Tesseract, Node.js i Jan (poglavlje 2).
3. U folderu MCP:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```
4. U Janu dodaj tri servera sa vrednostima koje je skripta ispisala (poglavlje 8).
5. Pokreni LLM server; Docker po želji: `docker build -t knowledge-code docker_code`.
6. Provera: `py books_mcp_server.py --check`, `py knowledge_mcp_server.py --check` i `py books_mcp_server.py --rag-missing` (treba 0).

### RAG baza i putanje

Baza pamti punu putanju svake knjige (npr. `C:\LocalRAG\Documents\Python\x.md`).

- **Ista putanja** na novom računaru → sve radi odmah.
- **Druga putanja** (drugo korisničko ime, drugi disk) → pretraga radi, ali `--rag-missing` vidi sve knjige kao nove, a ponovno ubacivanje bi napravilo duplikate. Tada ili obriši `RAG_DB` i pokreni `py build_rag_db.py` (danima), ili traži od Claude-a komandu koja prepravi putanje u bazi.
- Isti embedding model mora biti podešen i u Janu (`MODEL_NAME`, `RAG_DTYPE`); baza odbija drugi model.

Panel, enciklopedija, izvoz i Anki kartice ne zavise od putanje i rade odmah.

## 11. Važna pravila i rešavanje problema

Sistem nikad ne briše knjige: duplikati idu u `_duplicates\`, gotovi originali u `Input_Done\`, a originali `.md` ostaju u `_original_md.zip`.

### Pravila

- **Nikad `sync` / „sinhronizuj RAG“** u Janu: briše iz baze svaku knjigu koje više nema u `Documents`. Skripte koriste `ingest`, koji menja samo tu knjigu.
- **Ništa na disk D:** – sve je na C:.
- **Jedan posao u isto vreme** – dok se gradi baza, ne pretražuj RAG u Janu.
- **Isti embedding model** za pravljenje i pretragu (multilingual-e5-large, q8).
- Server ne traži API ključ; ne upisuj ga nigde.

### Kad nešto ne radi

| Simptom | Uzrok | Rešenje |
| --- | --- | --- |
| `can't open file …` | Nisi u folderu app | `cd C:\LocalRAG\app` |
| `(no model – will be done later)`, `URLError`, timeout | LLM server nedostupan ili `JAN_API_URL` nije postavljen | Pokreni server; posle `setx` otvori nov PowerShell |
| Server crven u Janu | Promenjena skripta ili pogrešna putanja | Proveri putanju (nova imena skripti), isključi pa uključi prekidač |
| `Retryable commit conflict` | Neko drugi piše u bazu | Ne pretražuj RAG dok posao radi; kasnije `--rag-ingest-missing` |
| Posao stane sa `⚠ disk` | Manje od 8 GB slobodno | Oslobodi prostor na C:, pokreni ponovo (nastavlja) |
| RAG odbija knjigu: model mismatch | Drugi model od onog u `RAG_DB\_model.json` | Isti `RAG_MODEL_NAME` kao baza |
| Anki dugme: `genanki is not installed` | Fali paket | `py -m pip install genanki pygments` |
| Docker: no image | Slika nije napravljena | `docker build -t knowledge-code docker_code` |
| `npx not found` | Nema Node.js | Poglavlje 2 |
| Stoji na jednoj knjizi bez ispisa duže od par minuta | Greška u pravilima | ■ Stop (ništa se ne kvari), javi ime knjige Claude-u |
| Tekst „vertikalan“, jedna reč po redu | Stara konverzija | `py books_mcp_server.py --clean-file "Documents\…\knjiga.md" --force` |

Ako greška nije u tabeli: u panelu otvori **Job history** → **output** tog posla i pošalji ispis Claude-u.

## 12. Destileria – svo znanje jedne oblasti, bez ponavljanja

Destileria čita **svaki deo svake knjige** jedne oblasti i svaku stvar zapiše jednom: komandu, opciju, funkciju, pojam, savet. Ono što druge knjige dodaju dopiše se, a primeri se stvarno pokreću. Rezultat su strane i Anki kartice za učenje.

| Korak | Šta se dešava |
| --- | --- |
| 1. Izvlačenje | Knjige od najnovije ka starijoj; Qwen iz svakog dela teksta izvuče stavke (ključ npr. `ls -d`, pitanje, kratak odgovor, primer). Tekst koji je bar 70% isti kao već pročitan se preskače. |
| 2. Spajanje | Ista stavka iz više knjiga postaje jedna; nove pojedinosti se dopišu, novija knjiga ima prednost, neslaganja se označe; broji se koliko knjiga je potvrđuje. |
| 3. Provera | Svaki primer se pokrene u Docker kontejneru bez mreže: bash u `destileria-bash` (Ubuntu sa probnim fajlovima), Python u `knowledge-code`. Čuva se stvarni ispis. |
| 4. Dokumentacija | Za svaku komandu iz bar 2 knjige poredi se njen `--help`; korisne opcije koje nijedna knjiga ne pominje dodaju se uz oznaku „iz dokumentacije“. |
| 5. Pokrivenost | Svaki deo teksta ima status (izvučeno, duplikat, bez znanja); nasumičnih 5% pročitanih delova se ponovo proveri i dopuni; rezultat je procenat. |
| 6. Strane | Teme po sekcijama, `000_Index.md`; `review.md` pokazuje šta traži tvoju odluku. |
| 7. Kartice | Jedna kartica po stavci (pitanje → odgovor + primer kao slika + stvarni ispis) → `Linux_destileria.apkg`. |

Pokretanje (ne treba RAG baza, pa može dok se baza pravi):

```powershell
py destileria.py --build-image
py destileria.py --run Linux
py destileria.py --status Linux
```

U panelu je to korak 7, a provere su sada korak 8. Prekid (Ctrl+C ili Stop) ne gubi ništa: sledeće pokretanje nastavlja. Sve je u `Documents\_Destileria\<oblast>\`.
