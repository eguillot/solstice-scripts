# Solstice pour CPU x86-64-v3 (AVX2 + FMA) : `Dockerfile-noble-avx2`

Cette image construit le même Solstice que `Dockerfile-noble` : Ubuntu 24.04,
commits épinglés, forks jdpipe, LibYAML statique dans `/opt/solstice-yaml`,
mêmes suites de tests et même structure d'archive. Deux choses changent :

1. **Embree 4.4.0 et oneTBB 2022.2.0-rc1 sont compilés depuis les sources**
   (`EMBREE_BINDIST=0`) avec `EMBREE_MAX_ISA=AVX2`. L'image ne télécharge plus
   l'Embree précompilé de Méso-Star, dont le niveau d'ISA n'est pas garanti.
2. **Les bibliothèques Star et Solstice sont compilées avec
   `-O3 -march=x86-64-v3`**. x86-64-v3 est le niveau Haswell : il comprend
   AVX2, FMA, BMI1/2, F16C, MOVBE et LZCNT, et le i9-10900K le prend aussi en
   charge. La même image tourne sur les deux machines. Elle n'utilise ni
   AVX-512 ni `-march=native`.

Machines visées : Intel i9-10900K (Comet Lake, 10 c / 20 t, Debian 13, bare
metal) et 2× Xeon E5-2620 v3 (Haswell-EP, 2 × 6 c / 12 t, 2 nœuds NUMA, VM ou
LXC sous Proxmox VE 9).

## Construction et lancement

```sh
# Depuis la racine du dépôt
docker build --platform linux/amd64 -t solstice-noble-avx2 \
    -f solstice-build/Dockerfile-noble-avx2 solstice-build

docker run --rm solstice-noble-avx2 solstice --version
docker run --rm solstice-noble-avx2 embree-info | grep -A1 Targets   # ISA Embree choisie
docker run --rm -e SOLSTICE_SKIP_CPU_CHECK=1 -v "$PWD:/host" \
    solstice-noble-avx2 sh -c 'cp solstice-*.tar.gz /host/'          # solstice-0.11-x86_64-noble-avx2.tar.gz
```

| ARG | Défaut | Rôle |
|---|---|---|
| `JOBS` | `4` | parallélisme de `make` |
| `EMBREE_ISA` | `AVX2` | `EMBREE_MAX_ISA` d'Embree. Valeurs acceptées par Embree 4.4.0 : `SSE2`, `SSE4.2`, `AVX`, `AVX2`, `AVX512` (vérifiées dans son `CMakeLists.txt` ; `AVX512SKX` reste un alias, `NONE` et `DEFAULT` existent aussi). Embree compile aussi toutes les ISA inférieures et choisit la meilleure à l'exécution. |
| `CPU_FLAGS` | `-O3 -march=x86-64-v3` | options de compilation des bibliothèques Star, de Solstice et de leurs tests |
| `USE_LTO` | `0` | `1` ajoute `-flto=auto -ffat-lto-objects` (aucun gain mesuré, voir plus bas) |

L'archive garde la structure `solstice-<ver>-<arch>-noble-avx2/usr/local/...`,
compatible avec l'installateur existant (`--strip-components=3`).

### Vérification du CPU au démarrage

Le point d'entrée (`avx2-entrypoint.sh`) lit `/proc/cpuinfo`. S'il manque
`avx2`, `fma`, `bmi1`, `bmi2`, `f16c`, `movbe` ou `abm`, il refuse de lancer
la commande, renvoie le code 132 et affiche un message au lieu de laisser
Solstice planter sur une instruction illégale :

```text
solstice-noble-avx2: this CPU lacks avx2 fma.
  ...
  AVX2 absent : type de CPU Proxmox ? In a Proxmox VE guest, set the VM's CPU
  type to "host" (or at least "x86-64-v3"); the default x86-64-v2-AES hides AVX2.
```

`SOLSTICE_SKIP_CPU_CHECK=1` désactive la vérification, par exemple pour copier
l'archive depuis une vieille machine.

### Exemple avec les variables OpenMP

```sh
docker run --rm -v "$PWD:/work" -w /work \
    -e OMP_PLACES=cores -e OMP_PROC_BIND=spread \
    solstice-noble-avx2 solstice -t 10 -D 0,75 -n 1000000 -R receiver.yaml plant.yaml

# bi-Xeon : entrelacement NUMA. set_mempolicy() exige CAP_SYS_NICE avec le
# profil seccomp par défaut de Docker (sinon « Operation not permitted »).
docker run --rm --cap-add SYS_NICE -v "$PWD:/work" -w /work \
    solstice-noble-avx2 numactl --interleave=all solstice -t 24 ...
```

## Patchs appliqués et justification

`Dockerfile-noble` et `configure-forks.sh` ne sont pas modifiés.
`configure-forks.sh` est appliqué tel quel, puis :

| # | Fichier | Patch | Pourquoi |
|---|---|---|---|
| 1 | `configure-avx2.sh` → `config.mk` de Star-Build | `EMBREE_BINDIST = 1` → `0` | Compile Embree 4.4.0 et oneTBB 2022.2.0-rc1 depuis les sources (recettes `src/sci-libs/embree_4.4.0.sh`, `embree4.mk.in`, `src/sys-libs/tbb.mk.in`) au lieu de télécharger `embree_4.4.0_gnu_linux64.tgz`. |
| 2 | `configure-avx2.sh` → `src/sci-libs/embree4.mk.in` | `-DEMBREE_MAX_ISA=AVX` → `-DEMBREE_MAX_ISA=${EMBREE_ISA}` | Star-Build plafonne Embree à AVX. Avec AVX2, les kernels SSE2, SSE4.2, AVX et AVX2 sont compilés, avec répartition à l'exécution. |
| 3 | `star-make.sh` (pas de patch de fichier) | `CFLAGS_RELEASE`, `CXXFLAGS_RELEASE` et `LDFLAGS_RELEASE` passés sur la ligne de commande de `make` | Les 13 projets Star de la chaîne (rsys, star-3d, star-3dut, star-sp, star-stl, polygon, star-cpr, star-sf, star-cem, ssol, sanim, solstice-pp, solstice) définissent tous `CFLAGS_RELEASE = -O2 -DNDEBUG $(CFLAGS_COMMON)`. Patcher leurs `config.mk` ne tiendrait pas : Star-Build refait `git reset --hard` à chaque `fetch_<lib>`. Une variable donnée en ligne de commande passe à tous les sous-`make` par `MAKEFLAGS` et prend le pas sur `config.mk`. `$(CFLAGS_COMMON)` reste non développée et se résout dans chaque projet : avertissements et durcissement (`-fstack-protector-strong`, `-fcf-protection`, …) sont conservés. `BUILD_TYPE=RELEASE` est inchangé. |
| 4 | `star-make.sh` | `-frecord-gcc-switches` | Enregistre les options de chaque unité dans `.GCC.command.line`. Cette section survit au `-s` des `LDFLAGS_RELEASE`. |
| 5 | Dockerfile, étape de tests | `taskset -c <2 CPU>` sur les tests ssol et solstice | Voir « Test sensible au nombre de CPU » ci-dessous. Aucun test n'est retiré ni désactivé. |

Chaque `sed` de `configure-avx2.sh` vérifie d'abord que sa cible apparaît
**exactement une fois** (`grep -c`), puis vérifie la valeur obtenue. Une
valeur d'`EMBREE_ISA` hors liste arrête aussi le build.

### Preuves dans le build

- **Options appliquées** : `verify-flags.sh /usr/local` lit `.GCC.command.line`
  de chaque `.so` et exécutable installé. Embree, oneTBB et Clipper2 sont
  exclus : ce sont des projets CMake avec leurs propres options. Le build
  échoue si une unité de compilation ne porte pas toutes les options de
  `CPU_FLAGS`, ou si une bibliothèque du chemin chaud manque. Extrait :

  ```text
  verify-flags: libs3d.so                  1 distinct command lines, all with: -O3 -march=x86-64-v3
  verify-flags: libssol.so                 1 distinct command lines, all with: -O3 -march=x86-64-v3
  verify-flags: solstice                   2 distinct command lines, all with: -O3 -march=x86-64-v3
  verify-flags: OK
  $ readelf -p .GCC.command.line /usr/local/lib/libs3d.so
    [     0]  GNU C99 13.3.0 -march=x86-64-v3 -O3 -std=c99 -fvisibility=hidden -fstrict-aliasing -fcf-protection=full -fstack-protector-strong -fPIC -fasynchronous-unwind-tables -fstack-protector-strong -fstack-clash-protection
  ```

  Avec `USE_LTO=1`, le script exige aussi une unité `GNU GIMPLE`
  (code généré à l'édition de liens).
- **Embree** : `EMBREE_MAX_ISA:STRING=AVX2` dans `CMakeCache.txt`, présence de
  `libembree_avx2.a`, et `embree-info` affiche
  `SSE2 SSE4.2 AVX AVX2 (compile time enabled)`.
- **ldd** : le build échoue si `libembree4.so.4` ou `libtbb.so.12` ne
  viennent pas de `/usr/local/lib`, que ce soit pour `solstice` ou pour
  `libs3d.so`, dans l'étape de build comme dans l'image finale :

  ```text
  libembree4.so.4 => /usr/local/lib/libembree4.so.4
  libtbb.so.12 => /usr/local/lib/libtbb.so.12
  ```

### Test sensible au nombre de CPU (préexistant, indépendant de l'AVX2)

`test_solstice_simulation_time_test01` à `test05` échouaient (SIGABRT) dans ce
build sur une machine à 4 CPU. Ils échouaient aussi avec `CPU_FLAGS=-O2`
(options d'origine), avec un Embree `AVX` et avec un Embree `SSE2`. Les
options d'optimisation ne sont donc pas en cause. Analyse :

- Le test compare une exécution `-T date -L lieu` à une exécution `-D` avec
  des angles imprimés en `%g` (6 chiffres). Les deux écarts-types doivent
  donner des intervalles ±2σ qui se recouvrent.
- Sur ces scènes, l'estimation est quasi déterministe et σ n'est qu'un
  résidu d'arrondi : 0, ou environ 1e-9 selon la répartition des
  échantillons entre threads. Le test ne passe que si l'un des deux σ vaut
  exactement 0, auquel cas sa tolérance devient E/1000.
- ssol dimensionne ses threads avec `omp_get_num_procs()`, qui suit
  l'affinité CPU et ignore `OMP_NUM_THREADS=2`. Mesures sur test01 :
  `-t 1/2/3` passent, `-t 4` échoue.

Correctif retenu, sans toucher aux tests : lancer les tests ssol et solstice
sous `taskset` sur 2 CPU, ce qui réalise les « 2 threads » que
`Dockerfile-noble` demande déjà via `OMP_NUM_THREADS=2`. Les 75 tests (ssol,
sanim, solstice) passent alors avec `-O3 -march=x86-64-v3`, FMA compris.
`Dockerfile-noble` a probablement le même problème sur un hôte à 4 CPU ou
plus, par exemple un runner GitHub. La correction de fond relève du fork
solstice : une tolérance relative dans `check_estimate`, ou des angles
imprimés en `%.17g`. Je ne l'ai pas faite, puisque les commits sont épinglés.

## Mesures

### Ce qui a été mesuré, et où

Je n'ai pas eu accès aux deux machines. Les mesures ci-dessous viennent de la
VM cloud qui a servi au développement : **4 vCPU « Intel Xeon @ 2.30GHz »**,
sans SMT, 1 nœud NUMA, AVX-512 présent mais non utilisé, partagée donc
bruitée. **Elles ne remplacent pas les mesures sur le i9 et le bi-Xeon :**
`bench.sh` est fourni pour ça.

**L'image `noble` d'origine n'a pas pu être construite ici** : l'hôte
`www.meso-star.com`, d'où Star-Build télécharge l'Embree précompilé, est
refusé par la politique réseau de cet environnement. La référence est donc
`solstice-ref-avx-o2` : ce même Dockerfile avec `EMBREE_ISA=AVX` et
`CPU_FLAGS=-O2`, c'est-à-dire les options de Dockerfile-noble et le plafond
AVX de Star-Build, mais avec un Embree compilé localement. L'écart avec le
binaire Méso-Star reste à mesurer sur vos machines (`bench.sh solstice-noble
...`).

Images comparées :

| image | Embree | bibliothèques Star |
|---|---|---|
| `solstice-ref-avx-o2` | source, max AVX | `-O2` (options d'origine) |
| `solstice-avx2embree-o2` | source, max AVX2 | `-O2` |
| `solstice-noble-avx2` (défaut) | source, max AVX2 | `-O3 -march=x86-64-v3` |
| `solstice-noble-avx2-lto` | source, max AVX2 | `-O3 -march=x86-64-v3 -flto=auto` |

### Monothread : effet des options de compilation

Mesuré avec 1 thread, peu sensible au voisinage de la VM. Médiane de 7
exécutions, temps du processus `solstice` en secondes (min–max entre
parenthèses).

| scène, 1 M échantillons, `-t 1` | ref AVX / -O2 | Embree AVX2 / -O2 | **AVX2 / -O3 v3** | AVX2 / -O3 v3 + LTO |
|---|---:|---:|---:|---:|
| `test01` (commande demandée) | 2,189 (2,14–2,31) | 2,184 (2,12–2,27) | **1,743 (1,72–1,79)** | 1,780 (1,73–1,83) |
| gain vs ref | 1,00 | 1,00 | **1,26** | 1,23 |
| champ 522 héliostats (`bench-field.py`) | 5,142 (5,00–5,50) | 5,073 (4,94–5,25) | **4,482 (4,44–4,55)** | 4,525 (4,36–4,64) |
| gain vs ref | 1,00 | 1,01 | **1,15** | 1,14 |

### Commande demandée, 4 threads (3 répétitions, médiane)

`solstice -t 4 -D 0,75 -n 1000000 -R yaml/test01_receiver.yaml yaml/test01.yaml`

| image | défaut (s) | `OMP_PROC_BIND=spread OMP_PLACES=cores` (s) |
|---|---:|---:|
| ref AVX / -O2 | 0,751 (0,72–0,85) | 0,859 (0,77–0,87) |
| AVX2 / -O3 v3 | 0,777 (0,69–1,06) | 0,728 (0,72–0,84) |
| AVX2 / -O3 v3 + LTO | 0,770 (0,69–0,83) | 0,767 (0,70–0,86) |

À 4 threads sur cette VM, la dispersion (±15 %) dépasse les écarts.
test01 tourne en moins d'une seconde : le temps est dominé par le
chargement de la scène et la création des threads. Le champ de 522
héliostats à 4 M d'échantillons donne la même conclusion (8,2 à 9,2 s, sans
écart significatif). Sur une VM partagée de 4 vCPU, le placement OpenMP
n'apporte rien de mesurable, ce qui est normal sans SMT ni NUMA.

### Conclusions

- **Le gain vient de `-O3 -march=x86-64-v3` sur les bibliothèques Star**
  (+15 à +26 % en monothread). Les sommes, produits scalaires et tirages
  aléatoires de ssol, star-sp et star-3d sont vectorisés en AVX2/FMA.
- **Embree AVX → AVX2 n'apporte rien de mesurable** sur ces scènes (+0 à
  +1 %). Avec des héliostats plans et un BVH peu profond, la traversée
  Embree ne domine pas le temps. Je garde quand même `EMBREE_ISA=AVX2` : ce
  n'est pas plus lent, c'est le bon niveau pour Haswell, et ça devient utile
  sur des géométries maillées (STL) plus lourdes.
- **LTO : aucun gain** (−3 à −1 %, dans le bruit). Les tests passent avec
  LTO, mais le chemin chaud traverse des frontières de bibliothèques
  partagées (ssol → s3d → embree), que LTO ne franchit pas. **`USE_LTO=0`
  par défaut.**
- **Résultats numériques** : identiques entre les images AVX2, avec ou sans
  LTO. Ils diffèrent de la référence d'environ 0,1 σ (FMA et ordre
  d'arrondi), ce qui est attendu et sans conséquence statistique.

### À mesurer sur vos machines

```sh
# Images : construire les trois variantes
docker build -t solstice-noble          -f solstice-build/Dockerfile-noble      solstice-build
docker build -t solstice-noble-avx2     -f solstice-build/Dockerfile-noble-avx2 solstice-build
docker build -t solstice-noble-avx2-lto --build-arg USE_LTO=1 \
             -f solstice-build/Dockerfile-noble-avx2 solstice-build

# i9-10900K : 10 contre 20 threads, défaut contre OMP_PROC_BIND/OMP_PLACES
solstice-build/bench.sh solstice-noble solstice-noble-avx2 solstice-noble-avx2-lto

# bi-Xeon : 12 contre 24 threads ; défaut, bind, interleave, bind+interleave
# (ajoutés automatiquement quand lscpu voit 2 nœuds NUMA)
solstice-build/bench.sh solstice-noble solstice-noble-avx2 solstice-noble-avx2-lto

# Scène plus représentative (optionnel)
python3 solstice-build/bench-field.py /tmp/field
solstice-build/bench.sh -n 4000000 -y /tmp/field/field.yaml solstice-noble solstice-noble-avx2
```

`bench.sh` écrit `results.csv`, `summary.md` (le tableau Markdown à coller
ici) et les sorties Solstice de chaque cas. Les images alternent à l'intérieur
de chaque répétition, et le temps est mesuré dans le conteneur, sans le
démarrage de Docker.

| machine | image | threads | réglage | médiane (s) | gain |
|---|---|---:|---|---:|---:|
| i9-10900K | noble / avx2 / avx2-lto | 10, 20 | défaut, bind | *à mesurer* | |
| 2× E5-2620 v3 | noble / avx2 / avx2-lto | 12, 24 | défaut, bind, interleave, bind+interleave | *à mesurer* | |

## Proxmox VE 9

### VM

Le type de CPU par défaut, **`x86-64-v2-AES`, n'expose pas l'AVX2** : l'image
s'arrête alors avec « AVX2 absent : type de CPU Proxmox ? ».

```sh
# Type de CPU : "host" (tout le jeu d'instructions du Xeon, pas de migration
# à chaud vers un autre modèle) ou au minimum "x86-64-v3".
qm set <vmid> --cpu host

# Topologie identique à l'hôte, NUMA activé, tous les threads alloués
# (2 sockets × 12 vCPU = 24 threads matériels ; cores 6 = cœurs physiques seulement)
qm set <vmid> --sockets 2 --cores 12 --numa 1

# Optionnel : lier chaque nœud NUMA virtuel au nœud physique correspondant
qm set <vmid> --numa0 cpus=0-11,hostnodes=0,memory=16384,policy=bind \
              --numa1 cpus=12-23,hostnodes=1,memory=16384,policy=bind
```

Dans l'interface : *Hardware → Processors → Type = host*, *Sockets = 2*,
*Cores = 12*, case *Enable NUMA*. Arrêtez puis redémarrez la VM : un simple
reboot depuis l'invité ne recharge pas le type de CPU.

### LXC (alternative sans couche de virtualisation)

Un conteneur LXC partage le noyau de l'hôte : il voit directement les
drapeaux du Xeon (pas de « type de CPU » à régler) et la vraie topologie
NUMA, sans surcoût de virtualisation. Pour y faire tourner Docker, activez
`features: nesting=1,keyctl=1` dans `/etc/pve/lxc/<ctid>.conf` (*Options →
Features*). Ne limitez pas `cores:`, ou mettez 24. Pour `numactl`, ajoutez
toujours `--cap-add SYS_NICE` au `docker run`. Selon le profil AppArmor du
conteneur, `set_mempolicy` peut rester refusé : testez avec
`docker run --rm --cap-add SYS_NICE solstice-noble-avx2 numactl --interleave=all true`.

### Vérifier l'AVX2 dans l'invité

```sh
grep -o -w -E 'avx2|fma|bmi2|movbe' /proc/cpuinfo | sort -u   # doit lister les 4
lscpu | grep -E 'Model name|Socket|NUMA node'                  # 2 nœuds NUMA attendus sur le bi-Xeon
docker run --rm solstice-noble-avx2 embree-info | grep -A1 'Targets'
docker run --rm solstice-noble-avx2 solstice --version         # message clair si AVX2 absent
```

## Réglages OpenMP recommandés

Ce sont des points de départ, à confirmer avec `bench.sh` : aucune mesure
SMT ni NUMA n'a été possible ici.

| machine | point de départ | justification |
|---|---|---|
| i9-10900K (1 socket, SMT) | `-t 20`, sans variable OMP ; comparer à `-t 10` + `OMP_PROC_BIND=spread OMP_PLACES=cores` | Le lancer de rayons Monte-Carlo est limité par la latence mémoire et les branchements, et profite en général du SMT. Sur un seul socket, le placement change peu de chose. |
| 2× E5-2620 v3 (2 nœuds NUMA) | `-t 24`, `OMP_PROC_BIND=spread OMP_PLACES=cores`, `numactl --interleave=all` (avec `--cap-add SYS_NICE`) ; comparer à `-t 12` | `spread` répartit les threads sur les deux sockets. Le BVH et la scène sont construits par le thread principal : en « first touch », toute leur mémoire tombe sur le nœud 0, et l'entrelacement répartit ces pages partagées en lecture entre les deux contrôleurs mémoire. |

Le résultat dépend du nombre de threads (`-t`), parce que les sous-flux
aléatoires sont répartis par thread. Pour reproduire un calcul, gardez le
même `-t` (et le même état RNG, voir plus bas).

## Deux machines en parallèle, puis fusion des résultats

Solstice n'a **pas d'option de graine**. Il a `-G istate=FICHIER:ostate=FICHIER`,
qui lit et écrit l'état du générateur Threefry-4×64 (Random123, à compteur).
Le fichier contient 4 mots de compteur, 4 mots de clé, puis la position dans
le bloc. L'état initial par défaut est `0 0 0 0 0 0 0 0 0`. Deux clés
différentes donnent **deux flux indépendants**, ce qui est la propriété de
conception d'un générateur à compteur. C'est vérifié ici :
`istate=0 0 0 0 0 …` reproduit exactement l'exécution par défaut, la clé 1
donne un flux différent et reproductible, et `ostate` garde la clé (le
compteur avance).

```sh
printf '0 0 0 0 0 0 0 0 0\n' > key0.rng      # = graine par défaut
printf '0 0 0 0 1 0 0 0 0\n' > key1.rng      # flux indépendant

# i9-10900K
docker run --rm -v "$PWD:/w" -w /w solstice-noble-avx2 \
    solstice -t 20 -D 0,75 -n 3000000 -G istate=key0.rng -o A.out -R rcv.yaml plant.yaml
# bi-Xeon, en même temps
docker run --rm --cap-add SYS_NICE -v "$PWD:/w" -w /w solstice-noble-avx2 \
    numactl --interleave=all \
    solstice -t 24 -D 0,75 -n 2000000 -G istate=key1.rng -o B.out -R rcv.yaml plant.yaml

# Fusion (Python 3, bibliothèque standard seulement)
python3 solstice-build/merge-mc.py A.out B.out > merged.out
```

Répartissez `-n` selon la vitesse relative des deux machines, mesurée avec
`bench.sh`, pour qu'elles finissent ensemble. Pour un calcul suivant, prenez
d'autres clés (2, 3, …) ou repartez des `ostate` de chaque machine.

`merge-mc.py` suit la grammaire de `solstice-output(5)`. Chaque valeur est
une estimation « E SE » sur les N expériences de son exécution. Pour des
exécutions indépendantes :

    E  = Σ Nᵢ·Eᵢ / Σ Nᵢ
    SE = √(Σ Nᵢ²·SEᵢ²) / Σ Nᵢ

Le script fusionne les résultats globaux, les récepteurs, les primaires
(pondérées par leur propre nombre d'échantillons), les couples
récepteur×primaire et les cartes VTK par maille (`per_primitive`). Il
vérifie que les deux entrées décrivent la même scène et les mêmes
directions solaires. Les efficacités, qui sont des rapports, sont fusionnées
par la même moyenne pondérée : c'est exact si les N sont égaux, au premier
ordre sinon. Validation sur le champ de 522 héliostats : deux exécutions de
200 000 échantillons (clés 0 et 1) fusionnées, comparées à une exécution de
400 000 échantillons. Le rapport médian des SE vaut 1,000 sur 3 582
estimations, et l'écart sur le flux absorbé est de 0,16 σ.

## Limites

- Mesures faites sur une VM cloud de 4 vCPU, pas sur le i9 ni le bi-Xeon.
  SMT, NUMA et `numactl` n'ont pu être mesurés que fonctionnellement.
- L'image `noble` d'origine (Embree Méso-Star) n'a pas pu être construite ici
  (hôte refusé par le réseau) ; la référence utilise les mêmes options, avec
  un Embree compilé localement.
- libyaml (analyse de l'entrée), Clipper2 (polygones 2D à la mise en place)
  et Embree/TBB (options CMake propres, répartition par ISA) ne reçoivent pas
  `CPU_FLAGS` : ils sont hors du chemin chaud, ou déjà optimisés par ISA.
- Embree signale que les modes FTZ/DAZ du MXCSR ne sont pas activés par
  l'application. Les activer dans ssol pourrait accélérer les calculs sur
  nombres dénormaux, mais c'est une modification du code de Solstice, pas de
  la construction : non fait.
- L'image exige x86-64-v3 : pour une machine plus ancienne, gardez
  `solstice-noble` (ou reconstruisez avec `EMBREE_ISA=AVX CPU_FLAGS=-O2`).
