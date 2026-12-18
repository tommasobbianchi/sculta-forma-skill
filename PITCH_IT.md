# Forma-model: una forma sola, scritta in testo, per ogni strumento di progettazione 3D

Quando un'IA aiuta a progettare o a ricostruire un pezzo da stampare, la forma vive in troppi posti: una foto, una scansione, un programma CAD, la memoria del modello linguistico. Ognuno la vede in modo diverso e nessuno la verifica davvero. **forma-model** mette al centro un unico file di testo (`model.forma`) che descrive il pezzo con quote parametriche, e controlla ogni risultato con numeri misurati.

![Il pezzo di esempio: viste frontale, laterale, dall'alto e isometrica](img/esempio_quad.png)

*Le quattro viste sono generate dallo script di testo in pochi millisecondi.*

## Vantaggi

- **Una sola verità.** Foto, scansione, richiesta a parole e CAD passano tutti dallo stesso script. Se cambia una quota, la cambi in un punto solo.
- **Numeri, non impressioni.** Volume, ingombro, fori passanti e tenuta stagna del solido si leggono dallo script. L'IA non risponde a memoria "dovrebbe andare": risponde con un confronto.
- **Ogni quota ha la sua origine.** `MISURATO` (calibro o scansione), `DATO` (tuo o da scheda tecnica), `IPOTESI` (vista in foto). Un'ipotesi non diventa mai una misura solo perché il modello si vede bene.
- **Verifica prima della stampa.** `compare.py` confronta lo script con l'esportazione del CAD o con la scansione e dice dove manca o avanza materiale. Si trovano gli errori prima di sprecare filamento.
- **Veloce.** Ricalcolare una variante dura circa 20 ms: si provano molte quote prima di toccare il CAD.
- **Funziona con il CAD che già usi.** FreeCAD e Orca CAD (ponte incluso, anche per estrusioni di poligoni); la trascrizione è guidata dallo script.
- **Si attiva da solo.** Un gancio avvisa, o blocca, quando si modifica il CAD senza aver prima scritto la forma. Non serve ricordarsi di invocarlo.
- **Gratuito e locale.** Il motore è [Sculta](https://github.com/wrong-nebula/sculta), un programma Rust che gira sul tuo computer. Nessun servizio a pagamento.

## Un caso reale: il gatto "calicat"

Da una scansione 3D reale (459 mila triangoli) abbiamo scritto lo script, lo abbiamo trascritto in FreeCAD e in Orca CAD e confrontato: volume identico (12 461 mm³ nello script) e confronto con la scansione ripulita: `match`, nessuna parte mancante o in eccesso.

![Il modello calicat ricostruito dallo script](img/calicat_iso.png)

Cosa è stato misurato (non solo affermato):
- Sculta e Orca CAD danno lo stesso volume entro lo 0,002 % (a 3 mm di collo: 12 321,773 contro 12 321,7735 mm³).
- Una scansione grezza di 459 mila triangoli bloccava Orca CAD per circa 6 minuti; ridotta con `decimate` (circa 0,23 s) lo scarto di volume è dello 0,04 – 0,06 %.

## Come si usa, in pratica

Non si lancia nessun comando: si parla con Claude Code e la skill parte da sola. I comandi qui sotto sono quelli che Claude esegue per te; puoi eseguirli anche a mano. Gli output sono veri (flangia di `examples/flangia.forma`).

### 1. "Disegnami un pezzo"

Scrivi: *"fai una flangia Ø80 spessa 10, foro centrale Ø20, 6 fori da M8 su una circonferenza di raggio 30"*.

Claude scrive prima lo script (`examples/flangia.forma`: ogni quota è una variabile con la sua etichetta), lo calcola e ti mostra il rendering. Solo dopo che l'hai approvato lo trascrive in FreeCAD o Orca CAD.

```bash
sculta eval --critique flangia.forma
# flange: WT=ok vol=53032.318 size=[80.00, 80.00, 23.90]   (WT=ok: solido chiuso, stampabile)
sculta eval --scene --render vista.png --view iso flangia.forma
```

### 2. "Cambia una quota"

Scrivi: *"i fori devono essere da Ø12, non Ø9"*. Claude cambia una riga e ricalcola in millisecondi, prima di toccare il CAD:

```bash
# hole_r = 4.5  ->  hole_r = 6
# volume 53032 mm3 -> 50097 mm3: sono 2935 mm3 di materiale in meno
```

### 3. "Il CAD ha fatto quello che volevo?"

Scrivi: *"ho esportato lo STL dal CAD, controlla che sia come lo script"*. Claude lo confronta con lo script:

```bash
python3 scripts/compare.py flangia.forma esportato.stl
# {"verdict": "match", "deviation_pct": 0.0, ...}        uscita 0: va bene
```

Se nel CAD i fori sono rimasti più piccoli, il confronto lo dice e dice dove:

```bash
python3 scripts/compare.py flangia.forma esportato_sbagliato.stl
# {"verdict": "differ", "missing_vol": 2935.0, "deviation_pct": 5.53,
#  "missing_bbox": [[-36, -32, 0], [36, 32, 10]]}        uscita 1: qui manca materiale
```

`missing_bbox` indica la zona dove manca materiale: lì guardi. Il confronto vede anche fori troppo piccoli o mancanti, perché conta i cerchi nelle sezioni.

### 4. "Ricostruisci questo pezzo da una scansione"

Scrivi: *"ecco la scansione del pezzo (calicat.stl), ricostruiscilo per stamparlo"*. Claude legge delle sezioni della scansione, scrive lo script, e lo confronta con la scansione finché dice `match`: è il caso del gatto più sotto. Se hai solo foto, serve almeno una misura vera (un calibro basta): senza quella nessun confronto numerico è possibile.

### 5. "Prima di stampare, controlla"

Scrivi: *"è stampabile? e ci passa una vite M4?"*. Lo script dà solido chiuso, spessori e volume; per le viti `sculta-cad hardware M4` dà foro filettato 3,3 mm, foro passante 4,5 mm, incasso testa e dado.

## Altri oggetti meccanici

Cinque pezzi scritti ciascuno in 4-10 righe (sorgenti in `examples/`), tutti solidi chiusi secondo `--critique`:

| | |
|---|---|
| ![Flangia](img/flangia.png) | ![Ingranaggio](img/ingranaggio.png) |
| **Flangia** Ø80 con mozzo e 6 fori su circonferenza (`flangia.forma`) | **Ingranaggio** 20 denti, modulo 2 (`ingranaggio.forma`) |
| ![Staffa a L](img/staffa_L.png) | ![Puleggia](img/puleggia.png) |
| **Staffa a L** con 6 fori e nervatura (`staffa_L.forma`) | **Puleggia a gola**, per rivoluzione di un profilo (`puleggia.forma`) |
| ![Vite e dado](img/dado_vite.png) | |
| **Vite e dado** esagonali M8 (`dado_vite.forma`) | |

Le immagini sono rendering del motore, non fotografie né esportazioni del CAD. Sono forme di esempio nate per questo pitch, non pezzi misurati.

## Installazione

Servono Linux o macOS, Rust (per compilare Sculta), Python 3 e [Claude Code](https://claude.com/claude-code).

```bash
# 1. il motore
git clone https://github.com/wrong-nebula/sculta
cd sculta && cargo build --release
# metti sculta, sculta-mcp nel PATH, ad esempio:
ln -s "$PWD/target/release/sculta" ~/.local/bin/sculta
ln -s "$PWD/target/release/sculta-mcp" ~/.local/bin/sculta-mcp

# 2. la skill
git clone https://github.com/tommasobbianchi/sculta-forma-skill ~/.claude/skills/forma-model

# 3. prova
sculta eval --critique ~/.claude/skills/forma-model/scripts/example.forma
python3 ~/.claude/skills/forma-model/scripts/test_compare.py
```

Poi, in una nuova sessione di Claude Code, basta descrivere un pezzo ("fai una staffa con quattro fori M3") o allegare una scansione: la skill si attiva senza comandi. Per Orca CAD, `orca_bridge.py --host` indica l'indirizzo dell'app (di default `127.0.0.1`).

## Limiti, detti chiaramente

- Il motore costruisce mesh, non vero B-rep: i cilindri sono poligoni (si alza `segs=`). Per il CAD parametrico vero serve la trascrizione in FreeCAD o Orca CAD.
- Oltre 200 mila triangoli l'importazione si blocca: riduci prima la scansione.
- Il gancio automatico è stato provato con FreeCAD, ScanRuler, Orca CAD e file `.scad`; Onshape no.
- Il STEP di Sculta (facce analitiche) non è ancora stato verificato aprendolo in FreeCAD.
- Skill e motore sono pubblicati con licenza GPL-3.0.

Repository: https://github.com/tommasobbianchi/sculta-forma-skill
