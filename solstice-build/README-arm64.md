# Solstice natif linux/arm64 (Apple Silicon)

`Dockerfile-noble-arm64` construit Solstice 0.11 (forks jdpipe, commits épinglés
identiques à `Dockerfile-noble`) dans un conteneur **linux/arm64 natif** : pas de
Rosetta, pas de `--platform linux/amd64`, et aucun binaire x86-64. Embree 4.4.0 et
oneTBB 2022.2.0-rc1 sont compilés depuis leurs sources pour AArch64.

```sh
# depuis la racine du dépôt
docker build --platform linux/arm64 -t solstice-noble-arm64 \
    -f solstice-build/Dockerfile-noble-arm64 solstice-build
docker run --rm solstice-noble-arm64 solstice --version
docker run --rm -v "$PWD:/host" solstice-noble-arm64 sh -c 'cp solstice-*.tar.gz /host/'
```

L'archive produite s'appelle `solstice-0.11-aarch64-noble.tar.gz` et garde la
structure des autres Dockerfiles (`tar --strip-components=1 -C /` pour l'image,
`--strip-components=3` pour l'installateur existant).

## Arguments de construction

| ARG | Défaut | Rôle |
|-----|--------|------|
| `JOBS` | `4` | jobs `make` parallèles |
| `EMBREE_ISA` | `NEON2X` | `NEON2X` (BVH 8 voies, NEON « double pumped ») ou `NEON` (BVH 4 voies) |
| `CPU_FLAGS` | `-march=armv8.4-a+fp16+dotprod` | ciblage CPU pour Embree, oneTBB (clang) et les bibliothèques Star (gcc) |
| `USE_LTO` | `0` | `1` ajoute `-flto=auto` aux bibliothèques Star |

`CPU_FLAGS` est testé au début du build avec **gcc et clang** (compilation et
exécution d'un programme) ; une valeur refusée par l'un d'eux, ou contenant
`native`, arrête le build. La valeur par défaut correspond au socle commun des
puces M1 à M4 (ARMv8.4-A + FP16 + produit scalaire), donc l'image tourne sur tous
les Mac Apple Silicon. `-mcpu=apple-m1` n'est **pas** utilisable : GCC 13
(Ubuntu 24.04) ne le connaît pas (`unknown value 'apple-m1' for '-mcpu'`), alors
que clang 18 l'accepte.

## Choix d'optimisation

* **Embree en NEON2X, compilé par clang.** Sous Linux aarch64, Embree 4.4.0
  propose `EMBREE_MAX_ISA=NEON|NEON2X`. NEON2X compile la cible « AVX2 » émulée
  sur deux registres NEON (BVH8, 8 boîtes par nœud). Avec
  `EMBREE_MAX_ISA=NEON2X`, Embree 4.4.0 ne compile **que** cette cible
  (`EMBREE_LOWEST_ISA` + `EMBREE_TARGET_AVX2`), sans repli NEON ; ce n'est pas
  gênant puisque toute puce AArch64 a NEON. NEON donne un BVH4. J'ai vérifié que **GCC 13 et clang 18 acceptent tous deux
  NEON2X** sous Linux aarch64 (compilation complète sans erreur) ; clang est
  utilisé pour Embree et oneTBB parce que c'est le compilateur avec lequel Intel
  teste la variante ARM (Apple Clang) et qu'il comprend les `-mcpu=apple-*`.
  Embree compile déjà en `-O3` ; `EMBREE_IGNORE_CMAKE_CXX_FLAGS=OFF` est
  nécessaire pour que `CPU_FLAGS` ne soit pas jeté par son CMake.
* **Bibliothèques Star en gcc** (rsys, star-3d, star-sp, star-sf, ssol, sanim,
  solstice, …) : gcc reste le compilateur de Solstice pour garder OpenMP via
  **libgomp**. Leur `CFLAGS_RELEASE` passe de `-O2` à `-O3 $(CPU_FLAGS)`.
  `BUILD_TYPE=RELEASE` est conservé.
* **Vérification** : tout est compilé avec `-frecord-gcc-switches` (gcc) /
  `-frecord-command-line` (clang). L'étape `configure-arm64.sh verify` du
  Dockerfile lit `readelf -p .GCC.command.line` de `libembree4`, `libtbb`,
  `libs3d`, `libssol` et `solstice`, contrôle `file`/`ldd`, refuse tout ELF x86
  sous `/usr/local` et interroge Embree (`rtcNewDevice("verbose=1")`) pour
  confirmer que la cible 8 voies est compilée.
* **LTO** : voir les mesures ci-dessous. Comme chaque bibliothèque Star est un
  `.so` séparé, LTO n'optimise qu'à l'intérieur d'une bibliothèque (pas
  d'inlining ssol → star-3d → Embree).

## Patchs appliqués (`configure-arm64.sh`)

Aucun Dockerfile existant ni `configure-forks.sh` n'est modifié. Chaque `sed` est
précédé d'un contrôle « la cible existe exactement une fois » et suivi d'une
vérification du résultat ; une cible absente fait échouer le build.

| Fichier | Patch | Pourquoi |
|---------|-------|----------|
| Star-Build `config.mk` | `EMBREE_BINDIST = 1` → `0` | sinon Star-Build télécharge `embree_4.4.0_gnu_linux64.tgz` (x86-64) |
| `src/sci-libs/embree4.mk.in` | `-DEMBREE_MAX_ISA=AVX` → `${EMBREE_ISA}`, + `EMBREE_IGNORE_CMAKE_CXX_FLAGS=OFF`, `CMAKE_{C,CXX}_COMPILER=clang{,++}`, `CMAKE_{C,CXX}_FLAGS=${CPU_FLAGS}` | `AVX` est une ISA x86 ; ciblage CPU et compilateur |
| `src/sys-libs/tbb.mk.in` | + `CMAKE_{C,CXX}_COMPILER=clang{,++}`, `CMAKE_{C,CXX}_FLAGS=${CPU_FLAGS}` | même chaîne et même ciblage que Embree |
| `src/misc/git.mk.in` | appel de `configure-arm64.sh star-lib` dans `build_<lib>`, après le `git reset --hard` de Star-Build | point d'injection unique pour les `config.mk` de chaque bibliothèque Star |
| `config.mk` de chaque bibliothèque Star (13) | `-fcf-protection=full` → `-mbranch-protection=standard` | **obligatoire** : option x86 (CET) refusée sur aarch64 par gcc (`not supported for this target`) et clang ; l'équivalent AArch64 est PAC + BTI |
| idem | `CFLAGS_RELEASE = -O2` → `-O3 ${CPU_FLAGS} -frecord-gcc-switches` | performance + audit |
| star-sp, star-cpr | `CXXFLAGS_RELEASE = -O2` → `-O3 ${CPU_FLAGS} -frecord-gcc-switches` | idem pour leur code C++ (générateurs Random123, Clipper) |
| star-sp | `AES_CFLAGS = -DWITH_R123_AES -maes` → `AES_CFLAGS =` | **obligatoire** : `-maes` (AES-NI) est x86 (`c++: error: unrecognized command-line option '-maes'`). Le `config.mk` de star-sp prévoit cette désactivation ; Solstice et ssol utilisent le générateur Threefry (`SSP_RNG_THREEFRY`), pas AES |
| toutes | refus de toute option x86 restante (`-maes`, `-msse*`, `-mavx*`, `-mfma`, `-fcf-protection`…) | garde-fou |
| idem, si `USE_LTO=1` | `-flto=auto -ffat-lto-objects` (compilation C et C++) et `-flto=auto -O3 ${CPU_FLAGS}` (édition de liens, sauf solstice-pp qui n'a pas de `LDFLAGS`) | évaluation LTO ; objets « fat » pour les étapes `ld -r` / `objcopy --localize-hidden` des archives internes de solstice |

Les variables d'environnement `CFLAGS` ne suffisent pas : les `config.mk` Star
affectent `CFLAGS` en dur, et Star-Build ne transmet que `BUILD_TYPE`,
`LIB_TYPE` et `PREFIX`.

## Mesures

> **Limite importante.** Ces mesures n'ont **pas** été faites sur un Mac Apple
> Silicon : l'environnement disponible était une VM Linux x86-64 à 4 vCPU, où
> l'image arm64 tourne sous émulation qemu (TCG). Les temps absolus n'ont aucun
> rapport avec un M1–M4 et l'émulation lisse les écarts SIMD : ils ne servent
> qu'à vérifier que chaque variante fonctionne et donne le même résultat.
> Les vraies mesures se font avec le script ci-dessous sur le Mac, ou avec le
> workflow `docker-arm64.yml` sur un runner GitHub ARM.

`solstice -t 4 -D 0,75 -n 1000000 -R yaml/test01_receiver.yaml yaml/test01.yaml`
(dans `cache/solstice/*`), 3 répétitions, médiane :

| Variante | Environnement | Exécutions (s) | Médiane (s) | Résultat (cos, 1re ligne globale) |
|----------|---------------|----------------|-------------|-------------------------------------|
| `EMBREE_ISA=NEON2X`, `USE_LTO=0` (défaut) | arm64 sous qemu, 4 vCPU | 40,41 / 41,21 / 43,27 | **41,21** | 0.965926 ± 2.52995e-09 |
| `EMBREE_ISA=NEON`, `USE_LTO=0` | arm64 sous qemu, 4 vCPU | 41,58 / 41,65 / 44,26 | 41,65 | 0.965926 ± 2.52995e-09 |
| `EMBREE_ISA=NEON2X`, `USE_LTO=1` | arm64 sous qemu, 4 vCPU | 40,26 / 40,94 / 41,02 | 40,94 | 0.965926 ± 2.52995e-09 |
| amd64 d'origine sous émulation | — | non mesuré | — | voir ci-dessous |
| référence amd64 **native** sur le même hôte (Embree AVX compilé depuis les sources) | x86-64 natif, 4 vCPU | 1,01 / 1,03 / 1,12 | 1,03 | 0.965926 ± 2.52995e-09 |

* NEON2X et NEON sont à égalité sous qemu (−1 %, dans le bruit) ; c'est
  attendu : qemu ne reproduit pas le débit SIMD réel, et `test01` ne contient
  qu'un réflecteur et un récepteur (quelques triangles), donc la largeur du BVH
  y joue peu. Le gain de NEON2X (BVH8) se verra sur de grands champs
  d'héliostats et sur du vrai matériel. NEON2X reste le défaut : c'est le choix
  par défaut d'Embree sur Apple Silicon et aucune régression n'a été mesurée.
* LTO : −0,7 %, dans le bruit, sans changement des résultats ni des tests.
  Pas « mesurablement plus rapide », donc **`USE_LTO=0` par défaut**.
* L'image amd64 d'origine n'a pas pu être construite ici : Star-Build y
  télécharge `embree_4.4.0_gnu_linux64.tgz` depuis `www.meso-star.com`, hôte
  bloqué par la politique réseau de l'environnement de test. Sur un Mac, la
  comparaison se fait avec `docker build --platform linux/amd64 -f
  solstice-build/Dockerfile-noble …` puis le même script.
* La ligne amd64 native ne sert qu'à chiffrer le coût de l'émulation qemu
  (environ 40×) sur cet hôte ; elle ne dit rien d'un Mac.
* Les quatre configurations donnent des résultats identiques bit à bit sur
  cette scène.

### Tests (ssol, sanim, solstice)

Les tests du Dockerfile d'origine sont conservés tels quels. Résultats sur
l'arm64 émulé, comparés à la même pile compilée nativement en amd64 :

| Suite | arm64 | amd64 (même sources) |
|-------|-------|----------------------|
| ssol (29 tests) | 28 OK, **`test_ssol_solver3` échoue** | 29 OK |
| sanim | OK | OK |
| solstice (41 tests) | 36 OK, **`test_solstice_simulation_time_test01..05` échouent** | **mêmes 5 échecs** |

* `test_solstice_simulation_time_test01..05` : défaut **antérieur, présent aussi
  sur amd64** au commit épinglé du fork. Le test compare une simulation
  lancée avec `-L lat,lon -T date` et une autre avec `-D az,el`, où les angles
  sont réécrits avec 6 chiffres significatifs (`%g`) ; la direction du soleil
  diffère alors d'environ 1e-6 (0.431194 contre 0.431195) alors que l'écart-type
  est d'environ 1e-9, et les intervalles à 2σ ne se recouvrent plus. Valeurs
  identiques sur arm64 et amd64.
* `test_ssol_solver3` : propre à aarch64. Le test vérifie l'écart-type estimé
  avec une tolérance absolue de 10 (`eq_eps(SE, std, 10)`) ; arm64 obtient
  `2531.44 ± 188.36` (attendu 2828 ± 199), amd64 `2842.57 ± 199.49`. Avec la
  même graine Threefry, les deux plateformes produisent un autre échantillon
  Monte-Carlo (179 coups sur la cible contre 201, pour 200 ± 14 attendus) : les
  deux sont statistiquement valides, mais l'écart-type de l'écart-type à
  N = 20 000 vaut environ 7, donc la tolérance de 10 laisse échouer environ un
  tirage sur six. Éléments vérifiés : le flux Threefry, l'échantillonnage
  star-sp et les fonctions libm sont identiques bit à bit entre les deux
  plateformes ; le résultat ne change ni avec `-O2` (options d'origine), ni avec
  `-ffp-contract=off` / `-fsigned-char` sur toutes les bibliothèques Star, ni
  avec Embree NEON, NEON2X ou sans FMA, ni avec 1, 2 ou 4 threads. La
  divergence vient donc d'un calcul flottant propre à l'architecture, en
  amont du générateur. Cause la plus probable, non prouvée : les inverses
  approchés des intersecteurs Embree (`rcpps` sur x86, `FRECPE` sur NEON), ou
  Clipper2 compilé par CMake. Un écart d'un ulp sur un seul rayon suffit à
  décaler la consommation des nombres aléatoires et donc tout l'échantillon.

**Conséquence : en l'état, l'étape de tests du Dockerfile échoue** (sur arm64
à cause de ces 6 tests, et sur amd64 à cause des 5 tests `simulation_time`
dans la configuration reproduite ici). Conformément à la consigne, aucun test
n'a été retiré, assoupli ni rendu non bloquant ; la suite à donner
(corriger les tests dans les forks jdpipe ou accepter ces échecs connus) reste
une décision à prendre.

### Piste non appliquée : `long double` dans star-sp

`ssp_rng_canonical()` (star-sp) multiplie à chaque tirage par un `long double`
(`tmp*rng->r`). Sur aarch64, `long double` fait 128 bits et est **émulé en
logiciel** (`__multf3`), contrairement au x87 80 bits sur x86. Le résultat est
exact (multiplication par 2^64), seul le coût diffère. Un patch source
(`double` au lieu de `long double`) pourrait accélérer tous les tirages
aléatoires ; il n'est pas appliqué, faute de pouvoir le mesurer sur du vrai
matériel, et parce que ce serait un patch du code source et non de la
configuration.

## Réglages Docker Desktop recommandés (Mac)

* **Resources → CPUs** : tous les cœurs performance, voire tous les cœurs
  (Solstice est parallélisé par OpenMP et passe très bien à l'échelle).
  **Memory** : 4 Go suffisent pour `test01` ; prévoir 8 Go et plus pour de
  grosses scènes et `JOBS` > 4 pendant le build (clang sur Embree consomme
  ~1 Go par job).
* **General → Virtual Machine Options** : *Apple Virtualization framework*
  (ou Docker VMM sur les versions récentes) ; laisser **désactivé** « Use Rosetta
  for x86_64/amd64 emulation » n'a pas d'effet sur cette image (tout est arm64),
  mais vérifier que l'image est bien arm64 : `docker image inspect -f '{{.Architecture}}' solstice-noble-arm64` → `arm64`.
* **Fichiers de sortie** : éviter les *bind mounts* (`-v "$PWD:/work"`) pour les
  gros fichiers produits par Solstice (dumps de chemins, VTK, sorties
  `-n` élevées) : le partage de fichiers macOS ↔ VM (VirtioFS) est bien plus lent
  que le disque de la VM. Écrire dans un volume nommé ou dans le conteneur, puis
  copier le résultat final :

  ```sh
  docker volume create solstice-out
  docker run --rm -v solstice-out:/work -w /work solstice-noble-arm64 \
      sh -c 'solstice -t 8 ... -o result.txt scene.yaml'
  docker run --rm -v solstice-out:/work -v "$PWD:/host" solstice-noble-arm64 cp /work/result.txt /host/
  ```

## OpenMP sur une puce à cœurs P et E

Solstice (`-t N`) lance `N` threads OpenMP (libgomp), et Embree/oneTBB sont
utilisés depuis ces threads.

* `-t` et `OMP_NUM_THREADS` : prendre **le nombre de CPU alloués à Docker**
  (`docker run --rm solstice-noble-arm64 nproc`). Dans la VM Linux, cœurs P et E
  apparaissent comme des vCPU indifférenciés ; macOS place les vCPU sur les cœurs
  physiques. Sur un M1/M2/M3 « de base » (4P+4E) : `-t 8` si 8 CPU sont
  alloués ; si Docker n'a que 4 CPU, `-t 4` (macOS les mettra en priorité sur les
  cœurs P). Ne pas dépasser le nombre de vCPU.
* `OMP_PROC_BIND=false` (défaut de libgomp) : **ne pas épingler** les threads.
  L'épinglage (`OMP_PROC_BIND=true/close/spread`) fixe un thread par vCPU, mais
  la VM ne sait pas quel vCPU tombe sur un cœur E à un instant donné : les
  threads épinglés sur des vCPU lents deviennent les retardataires. Solstice
  répartit les rayons dynamiquement, donc laisser l'ordonnanceur migrer les
  threads est le meilleur choix.
* Si la machine sert à autre chose pendant le calcul, réduire `-t` de 1 ou 2
  plutôt que d'allouer moins de CPU à Docker.

```sh
docker run --rm -e OMP_NUM_THREADS=8 -e OMP_PROC_BIND=false \
    -v solstice-out:/work -w /work solstice-noble-arm64 solstice -t 8 ...
```

## Reproduire le benchmark

```sh
docker build --platform linux/arm64 --target build --build-arg EMBREE_ISA=NEON2X \
    -t solstice-arm64-build -f solstice-build/Dockerfile-noble-arm64 solstice-build
docker run --rm -e N="$(docker run --rm solstice-arm64-build nproc)" solstice-arm64-build sh -c '
  cd /build/star-build/cache/solstice/*
  for i in 1 2 3; do
    s=$(date +%s.%N)
    solstice -t "$N" -D 0,75 -n 1000000 -R yaml/test01_receiver.yaml yaml/test01.yaml > /dev/null
    e=$(date +%s.%N); awk "BEGIN { printf \"%.2f\n\", $e - $s }"
  done | sort -n | sed -n 2p'
```

Le workflow manuel `.github/workflows/docker-arm64.yml` fait la même chose sur un
runner GitHub `ubuntu-24.04-arm` (vrai matériel Arm Neoverse).
