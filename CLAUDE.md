# Zion Stream — handoff pentru Claude Code

Muzică de pe YouTube/TikTok + MP3-uri proprii pe boxele Bose de la Zion Gardens,
printr-un streamer Arylic/Linkplay (aplicația 4Stream). Serverul rulează pe un
PC Windows de la bar (POS, mereu pornit), utilizatorii îl controlează din
browser de pe PC sau telefon. Utilizatorul (Duchy / Radu Stăuceanu) NU e
programator: lui i se vorbește în română, simplu, iar pașii lui se limitează la
GitHub Desktop (commit/push) și butoane în aplicație.

## Starea curentă

- Versiune: **v1.24.0**, publicată ca release pe GitHub, exe atașat de CI.
- Repo: `github.com/duchy-ctrl/zion-stream` (public — niciun secret în cod).
- Folder local: `Desktop/ZION/01 Aplicatie Zion Suite/zion-stream`, legat la
  GitHub Desktop. Asistentul face commit local; **push-ul îl dă Duchy manual**.
- Pe PC-ul barului: `C:\ZionStream\ZionStream.exe` + watchdog + auto-update.

## Arhitectură (zion-server.py, ~1500 linii, Flask, un singur fișier)

- **Pipeline audio**: `yt-dlp -f bestaudio -o - URL | ffmpeg -i pipe:0 -ar 44100
  -ac 2 -b:a 192k -f mp3 -` servit la `/api/audio/<vid>.mp3`. Streamerul
  Linkplay primește `setPlayerCmd:play:<URL-encodat>` pe
  `http://IP/httpapi.asp?command=...`. Firmware-ul vechi NU știe HTTPS și nici
  m4a/opus — de aceea releul MP3 pe HTTP simplu din LAN e obligatoriu.
- **yt-dlp**: FĂRĂ listă fixă de clienți (`YT_CLIENTS = ''` → implicitele
  yt-dlp). Lista veche `android,ios,tv,web_safari` a murit în dec. 2026. yt-dlp.exe
  e bundled în exe + o copie persistentă în `C:\ZionStream` care își face singură
  `-U` zilnic; piesele se rezolvă cu ea (`_info_cli`), nu cu modulul Python.
- **Auto-DJ** (`autodj_loop`): o piesă pe rând (un singur ffmpeg — PC-ul e slab,
  un „radio continuu" a dus la ffmpeg-uri în cascadă). Program: 09:00 „pool"
  (mixuri deep house), 19:30 „chill". Butoanele de playlist forțează un preset
  6h prin `/api/autodj/play/<key>`; `/api/autodj/program` revine la program.
- **Supraveghere**: la fiecare 20s întreabă `getPlayerStatus`; dacă streamerul
  nu redă, RELUĂ piesa din poziția scursă (`?t=<sec>`, `-ss` în ffmpeg-ul
  nostru, ÎNAINTE de `-i pipe:0`). După 4 reluări pe aceeași piesă → următoarea.
  Heartbeat în log la 5 min („Auto-DJ: merge (pool), mai are ~Ns").
- **Presete** (`PRESETS`): `pool`/`chill` = căutări de mixuri (3min–2h, shuffle);
  `stauc` = listă fixă de 50 nume de piese (rezolvate cu ytsearch1, cache
  persistent `zion-tracks.json`); `staucdj` = playlist colaborativ
  `PLda1zHZOq304`, recitit la 10 min (`refresh`), piesele noi se inserează
  imediat după cea curentă.
- **Cereri ad-hoc**: `/api/queue/add?url=...&now=1` (YouTube/TikTok; TikTok se
  ține în `_EXT_URLS` → `zion-urls.json`, id `u:<hash>`); „Muzica mea" =
  upload MP3 în `C:\ZionStream\muzica` (`/api/music/upload|list|play`, id
  `f:<nume>`, nume igienizate cu `safe_music_name`). `autodj_play_track`
  distinge cele trei tipuri de id: 11 caractere YouTube / `f:` / `u:`.
- **Update**: buton „⟳ Verifică update" + verificare la 6h. Pe exe: descarcă
  `ZionStream-new.exe` și iese; watchdog-ul (`zion-watchdog.bat`, pornit ascuns
  dintr-un VBS din Startup) face swap-ul și repornește. NU repara „serverul a
  murit după update" altfel — ăsta e mecanismul.
- **Build**: `.github/workflows/build.yml` — PyInstaller onefile pe tag `v*`,
  bundlează `zion-stream.html`, `ffmpeg.exe` (GyanD 7.1), `yt-dlp.exe`.
  `FROZEN` comută ASSET_DIR (_MEIPASS) vs DIR (folderul exe-ului).
- **UI** (`zion-stream.html`, un singur fișier, fără framework): căutare, cozi,
  playlisturi locale (localStorage), card Auto-DJ, „Redă ce am copiat",
  „Muzica mea". Mesajele apar și ca toast fix jos (pe telefon cele din card nu
  se văd). Port 8321; telefonul intră pe `http://IP-PC:8321`.

## Lecții plătite scump (nu le re-descoperi)

1. **Redarea serioasă se face pe SERVER**, nu din browser — tab-urile pe fundal
   sunt sugrumate și muzica „se oprea misterios" (v1.15 a rezolvat-o).
2. **Nu folosi `--downloader ffmpeg` la yt-dlp** pentru YouTube: ocolește
   protecțiile anti-throttling și fluxul moare la ~50s (bug-ul v1.18, reparat
   în v1.21 cu `-ss` în ffmpeg-ul nostru).
3. La o cădere **nu relua piesa de la început** — utilizatorul a auzit „aceeași
   melodie de 2034847 de ori". Reia din poziție sau treci mai departe.
4. Endpoint-urile chemate de butoane trebuie să răspundă **sub ~20s** (timeout
   în browser): nu rezolva zeci de piese sincron; întoarce id-urile și
   rezolvă în fundal (lecția v1.13).
5. Duchy vrea **mixuri lungi** la pool/chill — nu le înlocui cu piese scurte
   (am încercat în v1.17, m-a refuzat). Limita de 2h e compromisul acceptat.
6. Firewall-ul se pune cu `profile=any` — Windows marchează rețeaua barului ca
   „Public" și altfel telefoanele sunt blocate complet.
7. Linkplay cere URL-ul piesei **URL-encodat complet** (`quote(url, safe='')`).
8. Streamerul face **două GET-uri** per piesă (probe + play) — e normal, nu e bug.
9. „Cast" oficial din YouTube **nu se poate** (cere hardware certificat Google
   Cast) — echivalentul e „Redă ce am copiat". Nu promite altceva.

10. **Nu fixa clienții YouTube și nu rezolva piese cu modulul Python `yt_dlp`**
    din exe (înghețat la build). În dec. 2026 clientul `tv` a început să dea
    „The page needs to be reloaded” și oprea toată extragerea, chiar și cu
    yt-dlp la zi (v1.23 a schimbat doar unealta și NU a ajuns; v1.24 a scos
    lista). Înainte de un release pe tema asta, testează pe YouTube real cu
    ultimul yt-dlp și cu `--no-js-runtimes` (PC-ul barului nu are deno/node).

## Mediul de lucru (Cowork/sandbox — valabil și pentru tine dacă rulezi acolo)

- Sandbox-ul **nu are acces la YouTube** (proxy 403) — testează cu mock-uri
  (vezi tiparele din istoricul de commit-uri: monkeypatch pe `yt_dlp.YoutubeDL`,
  `streamer_status`, `autodj_play_track`, Flask `test_client`).
- Git pe mount-ul Cowork lasă `*.lock` care nu se pot șterge normal: rulează
  `find .git -name "*.lock" -delete` înainte ȘI după fiecare operație git,
  altfel GitHub Desktop dă „A lock file already exists".
- Teste UI: `node tests/test-harness.js zion-stream.html` (13 teste, mock DOM /
  fetch / localStorage; id-urile de test TREBUIE să aibă exact 11 caractere,
  altfel `VID_RE` le respinge).
- `python3 -m py_compile zion-server.py` înainte de orice commit.

## Fluxul de livrare (așa lucrează Duchy)

1. Modifici codul, crești `VERSION` în zion-server.py ȘI `version.txt` (sincron!).
2. Teste → commit local (el are user.name="Duchy").
3. **Duchy dă push din GitHub Desktop** (zice „gata" / „am dat push").
4. Release pe GitHub cu tag `vX.Y.Z` (fără assets manuale — CI atașează exe-ul
   în 2-3 min; „Assets 2 / Loading" imediat după publish e normal).
5. Duchy apasă „⟳ Verifică update" în aplicație.
6. Debugging la distanță: el trimite poze cu `localhost:8321/api/logs` —
   citește-le cu atenție, acolo s-au văzut toate bug-urile reale.

## Config & fișiere care NU intră în git

`zion-config.json` (ține un GitHub token fine-grained doar pentru upload de
loguri — nu-l comite niciodată), `zion-state.json`, `zion-tracks.json`,
`zion-urls.json`, `zion-log.txt*`, `muzica/`, `ZionStream-new.exe`, `yt-dlp.exe`.
Instalatorul public: `https://raw.githubusercontent.com/duchy-ctrl/zion-stream/main/instaleaza.bat`
(rulat ca Administrator; oprește watchdogii după commandline match, descarcă în
`ZionStream-new.exe` apoi mută — altfel „Permission denied" pe exe-ul care rulează).

## Nerezolvate / de verificat la următoarea sesiune

- Confirmare de la Duchy că v1.21/v1.22 au oprit definitiv „se oprește muzica"
  (ultimul raport confirmat era bucla de reluare la 50s, reparată în v1.21).
- Butonul „Stauc" — nu s-a confirmat dacă toate cele 50 de piese găsite sunt
  versiunile corecte; dacă raportează nepotriviri, ajustează numele din
  `PRESETS['stauc']['tracks']` (căutarea e ytsearch1 pe nume).
- Playlistul colaborativ `staucdj` — dacă `Preset staucdj: 0 piese` în loguri,
  playlistul e privat (trebuie Public/Unlisted în YouTube Music).
- Workflow-ul de build se numește „1.13.0" (redenumit de Duchy) — inofensiv,
  dar poate fi redenumit „Build Windows exe" cu ocazia unui commit.
