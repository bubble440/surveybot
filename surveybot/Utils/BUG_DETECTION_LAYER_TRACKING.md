# BUG DETECTION LAYER --- SUIVI DU CHANTIER

**Projet :** SurveyBot\
**Statut :** EN COURS D'IMPLÉMENTATION --- BDL-0, 1, 3, 4 et 5 v1 clos ; BDL-2b livré et validé en run local ; BDL-5 v2 : collecte, oracle minimal (câblé dans la collecte) et outil de mesure livrés, annotation du corpus CTA à faire ; BDL-6 à 9 non commencés (état au 2026-12-12, voir §25 ; aucun verdict d'oracle n'alimente failure_cases / AutoFix)\
**Périmètre :** détection indépendante et évaluation des anomalies
d'exécution avant déclenchement de l'AutoFix\
**Relation avec l'AutoFix :** amont direct du pipeline de failure cases
/ diagnostic / correction

------------------------------------------------------------------------

## 1. Contexte

Le pipeline d'AutoFix a été créé pour automatiser une activité qui était
auparavant principalement manuelle :

``` text
page live / mode attach
        ↓
Wilfried constate visuellement un bug
        ↓
description du bug
        ↓
snapshot + fichiers + contexte
        ↓
diagnostic préparé pour Claude
        ↓
prompt transmis à Claude Code / Codex
        ↓
correctif
        ↓
tests
        ↓
intégration
```

Cette méthode fonctionne, mais elle présente deux limites structurelles
:

1.  la vitesse d'identification des incidents dépend d'une intervention
    humaine ;
2.  rien ne garantit, à elle seule, qu'un correctif adopté aujourd'hui
    ne sera pas rendu obsolète ou altéré par une évolution ultérieure du
    core.

Le pipeline AutoFix répond principalement au deuxième problème et
automatise la chaîne :

``` text
incident
→ failure case
→ replay
→ diagnostic
→ contexte
→ prompt
→ patch isolé
→ validation
→ confiance
→ revue
→ merge
```

Mais cette chaîne suppose une chose essentielle :

> **le système doit d'abord savoir qu'un incident existe.**

C'est précisément le problème traité par ce chantier.

------------------------------------------------------------------------

# 2. Problème fondamental

Le problème n'est pas simplement de savoir si
`question_block_validator.py` ou `action_validator.py` contient
suffisamment de règles.

La question fondamentale est :

> **Comment SurveyBot sait-il qu'il vient réellement de rencontrer un
> bug lorsque le résultat produit peut lui-même être incorrect sans
> générer de signal d'erreur ?**

Exemple :

``` text
DOM réel
   ↓
extracteur
   ↓
résultat incorrect
   ↓
validator
   ↓
PASS
```

Le pipeline AutoFix ne peut rien corriger si aucune anomalie n'est
détectée.

Cela introduit un risque de faux négatif :

``` text
BUG RÉEL
   ↓
non détecté
   ↓
aucun failure case
   ↓
aucun diagnostic
   ↓
aucun AutoFix
```

La priorité de ce chantier est donc de fiabiliser **l'oracle de
détection**, avant de chercher à augmenter davantage l'autonomie du
moteur de correction.

------------------------------------------------------------------------

# 3. Objectif du Bug Detection Layer

Le Bug Detection Layer doit fournir une observation indépendante et
continue du comportement de SurveyBot.

Il ne doit pas nécessairement déterminer immédiatement la cause exacte
du bug.

Son rôle premier est de répondre à :

> **L'exécution observée est-elle suffisamment incohérente pour être
> considérée comme normale, suspecte ou défaillante ?**

Le modèle conceptuel retenu est :

``` text
PASS
    comportement cohérent, aucun signal fort

SUSPECTED
    incohérence détectée, mais preuve insuffisante pour affirmer un bug

BUG_CONFIRMED
    preuve suffisamment forte d'un comportement incorrect
```

Le niveau `SUSPECTED` est important : le système ne doit pas être forcé
à transformer toute incertitude en `BUG` ou `PASS`.

------------------------------------------------------------------------

# 4. Trois familles de bugs à couvrir

La Phase 1B historique s'est principalement concentrée sur l'extraction
et les actions. Le Bug Detection Layer doit explicitement couvrir une
troisième famille : les CTA.

## 4.1 Bugs d'extraction

Questions à détecter :

-   information réellement perdue ;
-   bloc absent ;
-   options manquantes ;
-   question polluée ;
-   doublons ;
-   mauvais `itype` ;
-   limites de sélection incohérentes ;
-   représentation incompatible avec les éléments observables ;
-   information visible et pertinente qui n'est couverte par aucune
    représentation exploitable.

Mais une différence entre DOM et résultat SurveyBot n'est **pas
automatiquement un bug**.

------------------------------------------------------------------------

## 4.2 Bugs d'action / sélection

Questions à détecter :

-   cible introuvable ;
-   option introuvable ;
-   action non appliquée ;
-   mauvaise option sélectionnée ;
-   sélection multiple incomplète ;
-   sélection inattendue ;
-   valeur de champ incorrecte ;
-   dispatcher signalant un échec alors que l'état attendu est présent ;
-   dispatcher signalant un succès alors que l'état attendu n'est pas
    confirmé.

Le cas IFOP zip2city a notamment montré :

``` text
dispatcher_success = false
≠
preuve certaine que l'état attendu est absent
```

Le DOM post-action peut constituer une preuve indépendante du résultat
du dispatcher.

------------------------------------------------------------------------

## 4.3 Bugs de CTA / navigation

Les CTA doivent être considérés comme une famille à part entière.

Exemples :

-   CTA non trouvé ;
-   mauvais CTA choisi ;
-   clic non exécuté ;
-   clic exécuté mais transition attendue absente ;
-   navigation réussie malgré un signal d'échec ;
-   transition interne réussie sans navigation classique.

Le CTA ne doit pas être traité comme une simple action de sélection.

------------------------------------------------------------------------

# 5. Particularité essentielle des CTA

`cta_handler.py` contient plusieurs modèles de CTA et plusieurs
contextes d'exécution : boutons texte, boutons icône, CTA structurels
propres à certaines sources, variantes dans les iframes, etc.

Il existe également des comportements où un clic est volontairement
suivi d'une modification interne de la page plutôt que d'une navigation
classique.

Exemple : une page de type slider peut changer d'état ou de panneau sans
changement d'URL et sans nouvelle page HTML.

Donc :

``` text
clic CTA
↓
URL inchangée
```

ne signifie pas automatiquement :

``` text
BUG
```

Le Bug Detection Layer doit rechercher une **transition attendue**, pas
uniquement une navigation classique.

Conceptuellement :

``` text
CTA
 │
 ├── navigation classique
 │      └── URL/document/page change
 │
 ├── transition interne
 │      └── état DOM/UI pertinent change
 │
 ├── CTA_INTERCEPT_ONLY
 │      └── aucune navigation attendue
 │
 └── véritable échec
        └── aucune transition attendue détectable
```

Le mode `CTA_INTERCEPT_ONLY` doit être explicitement pris en compte :
lorsqu'il est activé, l'absence de navigation est le comportement
attendu.

------------------------------------------------------------------------

# 6. Principe d'indépendance de l'oracle

Le Bug Detection Layer ne doit pas devenir une copie de
`dom_analyzer.py`, `action_dispatcher.py` ou `cta_handler.py`.

Il doit conserver une distance suffisante avec le mécanisme qu'il
observe.

Principe :

``` text
SurveyBot
   ↓
résultat produit
   ↓
observation indépendante
   ↓
cohérence / contradiction
```

L'oracle n'a pas besoin de savoir reproduire toute la logique métier du
core.

Il cherche plutôt des preuves indépendantes ou complémentaires :

-   présence d'éléments DOM ;
-   états avant / après ;
-   éléments interactifs ;
-   transitions observables ;
-   contradictions entre le résultat du bot et l'état réel de la page ;
-   cohérence entre plusieurs signaux.

------------------------------------------------------------------------

# 7. Attention aux règles historiques du core

Une difficulté importante a été identifiée pendant la conception.

Certaines règles du projet ont été créées tôt pour modifier
volontairement la représentation de certaines informations.

Exemple :

``` text
DOM
→ plusieurs éléments / options
→ règle historique
→ représentation SurveyBot volontairement différente
```

Le cas conceptuel « Autre / AUTRE » illustre ce problème : certains
éléments peuvent être volontairement ignorés, regroupés ou traités comme
auxiliaires afin de ne pas polluer le prompt destiné au modèle de
réponse.

Par conséquent :

``` text
DOM = 6 éléments
SurveyBot = 5 éléments
```

ne suffit pas à conclure :

``` text
BUG
```

La différence peut être une transformation intentionnelle.

## Décision de conception

Le Bug Detection Layer ne doit pas, dans sa première version, devenir un
lecteur complet de toutes les règles historiques du core.

Sinon :

``` text
oracle
→ comprend dom_analyzer
→ comprend ses exceptions
→ comprend les exceptions des exceptions
→ devient une copie du core
```

Ce serait contraire à l'objectif d'indépendance.

Le détecteur doit plutôt rechercher des contradictions suffisamment
fortes pour signaler :

``` text
PASS
SUSPECTED
BUG_CONFIRMED
```

Une règle historique ne doit être supprimée ou déclarée obsolète
uniquement parce qu'elle complique la détection.

Si une règle est réellement devenue obsolète, sa suppression relève
d'une décision séparée sur le core.

Cette décision séparée est désormais cadrée : voir §20 ter (retrait des
règles parasites, phase BDL-9) et §20 bis (contrat de représentation
attendue).

------------------------------------------------------------------------

# 8. Distinction entre extraction brute et interprétation

Le projet ne réalise pas uniquement :

``` text
DOM → extraction
```

Il existe conceptuellement plusieurs niveaux :

``` text
DOM brut
   ↓
détection de structures
   ↓
interprétation
   ↓
normalisation
   ↓
représentation SurveyBot
   ↓
génération du prompt
```

Le Bug Detection Layer doit donc distinguer :

``` text
élément absent
```

de :

``` text
élément volontairement transformé / absorbé / ignoré
```

Cette distinction est essentielle pour éviter une explosion de faux
positifs.

------------------------------------------------------------------------

# 9. Oracle d'action : principe avant / après

Pour les actions, l'observation avant et après action constitue un
signal particulièrement important.

Conceptuellement :

``` text
état avant
   ↓
action
   ↓
état après
```

Le système peut alors distinguer :

``` text
état attendu absent avant
+
état attendu présent après
→ action probablement effective
```

de :

``` text
état attendu absent avant
+
état attendu absent après
→ action suspecte / potentiellement échouée
```

et :

``` text
dispatcher = failure
+
état attendu présent après
→ possible faux négatif du dispatcher
```

La capture `pre_action_dom.html` déjà ajoutée à l'observabilité est
particulièrement utile pour cette approche.

*Implémentation v1 de l'oracle (2026-11-04)* : l'oracle livré (BDL-3)
compare uniquement l'état « après » au succès annoncé par le dispatcher.
L'état « avant » est persisté dans `action_trace.json` mais n'entre pas
dans le verdict : la transition avant / après décrite ci-dessus n'est pas
encore exploitée. Conséquences : « attendu absent avant et après » n'est
détecté que s'il aboutit à `FALSE_POSITIVE` (succès annoncé, état non
atteint), et une action sans effet sur un état déjà conforme avant est
classée `CONFIRMED`.

------------------------------------------------------------------------

# 9 bis. Principe commun : état / comportement attendu

Le Bug Detection Layer ne doit pas seulement constater qu'un comportement
est différent ou qu'un bug peut être rejoué. Pour qu'un cas soit exploitable
par l'AutoFix, il faut pouvoir distinguer :

``` text
comportement observé
        ≠
comportement attendu
```

Ce principe vaut pour les trois familles, avec un oracle adapté à chacune.

### Extraction

``` text
DOM / page initiale
        ↓
extraction
        ↓
représentation observée
        ↓
représentation attendue
        ↓
comparaison
```

L'état attendu concerne la représentation SurveyBot attendue, et non une
égalité mécanique entre le DOM brut et la sortie du bot. Une différence DOM
peut être volontairement transformée, absorbée ou ignorée par une règle
d'interprétation existante.

### Action

``` text
état avant
   ↓
action
   ↓
état observé
   ↓
état attendu
   ↓
comparaison
```

Le replay post-patch doit donc vérifier que le patch produit réellement
l'état attendu. Le simple fait que le symptôme initial ne soit plus observé
ne suffit pas.

### CTA

``` text
état avant
   ↓
CTA
   ↓
transition observée
   ↓
transition attendue
   ↓
comparaison
```

La transition attendue peut être une navigation classique, une transition
interne, un changement de slide/panneau ou un autre changement fonctionnel
observable. Le changement d'URL n'est jamais un oracle universel.

Cette structure permet d'utiliser le même principe de preuve pour les trois
familles sans créer trois systèmes de validation indépendants.

------------------------------------------------------------------------

# 9 ter. Replay : rôle fondamental dans la validation

Le replay est une condition de confiance fondamentale du chantier, mais il
ne doit pas être réduit à :

``` text
rejouer le bug
→ constater qu'il a disparu
```

La chaîne attendue est :

``` text
scénario original
      ↓
replay pré-patch
      ↓
reconfirmation du comportement défaillant
      ↓
patch
      ↓
replay post-patch du même scénario
      ↓
vérification de l'état / comportement attendu
      ↓
CORRECTIF_CONFIRME / BUG_PERSISTANT / NON_CONCLUANT
```

Un patch ne doit donc pas être considéré comme correct uniquement parce que
le signal du bug original n'apparaît plus. Il faut établir que le résultat
obtenu correspond au comportement attendu lorsque celui-ci est suffisamment
observable.

La classification de rejouabilité reste déterminante :

``` text
STATIC_DOM
BROWSER_CAPSULE
TRACE_REPLAY
EXTERNAL_NON_REPLAYABLE
```

Un cas non entièrement rejouable ne doit jamais être présenté comme une
preuve locale complète. `TRACE_REPLAY` permet d'exploiter les faits capturés
sans prétendre avoir reproduit une interaction provider impossible à
reconstituer fidèlement. `EXTERNAL_NON_REPLAYABLE` reste une conclusion
valide, orientée vers une validation live lorsque nécessaire.

Le replay est donc à considérer comme un partenaire direct du Bug Detection
Layer :

``` text
BUG DETECTION
    ↓
preuve d'un comportement incorrect
    ↓
FAILURE CASE
    ↓
REPLAY
    ↓
preuve pré-patch
    ↓
PATCH
    ↓
preuve post-patch contre l'état attendu
```

------------------------------------------------------------------------

# 9 quater. Extractor Integrity et faux correctifs

`Extractor Integrity` conserve son rôle de garde-fou de l'intégrité du core
et des fonctions protégées. Il ne doit pas être remplacé par le replay ni
absorbé dans le Bug Detection Layer.

Les responsabilités sont distinctes :

``` text
Extractor Integrity
→ le patch a-t-il modifié illicitement un comportement protégé ?

Replay + oracle fonctionnel
→ le patch produit-il réellement le comportement attendu ?
```

Les deux contrôles sont complémentaires.

Les idées de rejeu de cas voisins, de bibliothèque de régression et de
détection de conflits entre correctifs restent pertinentes, mais elles sont
des mécanismes complémentaires et ne doivent pas être artificiellement
fusionnées avec `Extractor Integrity`.

------------------------------------------------------------------------

# 10. Oracle CTA : principe avant / action / transition

Pour les CTA, l'observation doit être adaptée au type de transition
attendu.

Conceptuellement :

``` text
état avant
   ↓
CTA identifié
   ↓
clic tenté
   ↓
état après
   ↓
transition observable ?
```

Les signaux possibles peuvent inclure, selon le cas :

-   changement d'URL ;
-   changement de document ;
-   changement d'état DOM ;
-   changement d'un panneau ou d'un slider ;
-   évolution d'un indicateur de page ;
-   modification d'un état interactif ;
-   disparition / apparition d'éléments pertinents.

Aucun de ces signaux ne doit être considéré universellement obligatoire.

------------------------------------------------------------------------

# 11. L'IA n'est pas le fondement du détecteur

Une IA spécialisée dans la détection des bugs peut être envisagée, mais
elle ne doit pas être considérée comme un oracle absolu.

Architecture à éviter :

``` text
DOM + résultat
      ↓
IA
      ↓
BUG / PAS BUG
```

Le modèle peut lui-même produire un faux positif ou un faux négatif sans
preuve indépendante.

Architecture privilégiée :

``` text
signaux déterministes / observables
        ↓
contradictions ou anomalies
        ↓
SUSPECTED / BUG_CONFIRMED
        ↓
IA éventuelle pour interprétation
```

L'IA peut donc devenir un interprète de preuves complexes, mais ne doit
pas être la seule source de vérité.

------------------------------------------------------------------------

# 12. Le Bug Detection Layer doit être évalué lui-même

La question centrale n'est pas seulement :

> « Combien de bugs savons-nous détecter ? »

Elle est :

> **« Combien de vrais bugs laissons-nous passer ? »**

Il faut donc constituer progressivement un jeu de cas réels :

``` text
cas réel
→ vérité connue
→ résultat du détecteur
```

Taxonomie minimale :

``` text
TP — vrai bug détecté
FN — vrai bug non détecté
FP — absence de bug signalée comme bug
TN — absence de bug correctement laissée en PASS
```

Les cas historiques de SurveyBot constituent le point de départ naturel
de cette base d'évaluation.

------------------------------------------------------------------------

# 12 bis. Faisabilité du Bug Detection Layer

La faisabilité du chantier doit être évaluée séparément de la faisabilité
générale de l'AutoFix. Le BDL ne nécessite pas de comprendre 100 % des
sites ni de reconstruire le moteur SurveyBot. Son objectif est plus limité :
identifier avec suffisamment de fiabilité les contradictions observables
et refuser de conclure lorsque la preuve est insuffisante.

Évaluation initiale :

| Domaine | Faisabilité estimée |
|---|---|
| Détection des anomalies d'extraction | Élevée |
| Détection des anomalies d'action | Élevée |
| Détection des anomalies CTA | Moyenne à élevée |
| Vérification d'un état attendu | Élevée pour les cas déterministes |
| Replay extraction | Déjà largement couvert par l'infrastructure existante |
| Replay action | Déjà largement couvert sur le périmètre retenu |
| Replay CTA | À étendre selon les transitions réellement observées |
| Détection automatique de 100 % des bugs | Non réaliste |
| Objectif stable de 80–90 % | Réaliste sous réserve de mesure sur cas réels |

La principale difficulté n'est donc pas de détecter une anomalie simple.
Elle est de construire des preuves suffisamment fortes pour distinguer :

``` text
comportement réellement incorrect
vs
comportement inhabituel mais valide
vs
comportement dont la preuve est insuffisante
```

Le BDL doit rester indépendant sans devenir un second SurveyBot. C'est cette
contrainte qui doit limiter le nombre de règles, de branches et de fallbacks.

Le critère de faisabilité n'est donc pas « détecter tous les bugs », mais
plutôt :

``` text
réduire significativement les bugs silencieux
+
maintenir les faux positifs à un niveau acceptable
+
refuser explicitement les cas non prouvables
```

Une première implémentation déterministe est donc suffisamment crédible
pour être développée et mesurée avant d'envisager une couche IA.

# 13. Benchmark de détection

Le benchmark doit contenir au minimum :

### Extraction

``` text
vrai bug / détecté
vrai bug / non détecté
fausse alerte / correctement ignorée
transformation volontaire / correctement ignorée
```

### Action

``` text
action réellement échouée / détectée
action réellement échouée / non détectée
dispatcher faux négatif / détecté
dispatcher faux positif / détecté
```

### CTA

``` text
CTA réellement échoué / détecté
CTA réellement échoué / non détecté
navigation réussie / correctement reconnue
transition interne réussie / correctement reconnue
CTA_INTERCEPT_ONLY / correctement ignoré
```

Le benchmark doit privilégier les cas réels plutôt qu'une grande
quantité de scénarios synthétiques sans rapport avec les DOM rencontrés.

------------------------------------------------------------------------

# 14. Échantillonnage humain

L'objectif final est de supprimer le contrôle visuel systématique.

Mais il n'est pas nécessaire de supprimer immédiatement toute
intervention humaine.

Une stratégie progressive peut être :

``` text
exécutions réelles
      ↓
Bug Detection Layer
      ↓
┌───────────┬────────────┬────────────────┐
│ PASS      │ SUSPECTED  │ BUG_CONFIRMED  │
└───────────┴────────────┴────────────────┘
      ↓           ↓               ↓
   faible      observation       AutoFix
   contrôle
```

Une partie des `PASS` peut également être échantillonnée pour rechercher
des faux négatifs.

Cela transforme l'humain :

``` text
contrôleur permanent
```

en :

``` text
instrument d'échantillonnage / amélioration du détecteur
```

Le contrôle humain ne disparaît donc pas immédiatement ; il devient
progressivement moins fréquent.

------------------------------------------------------------------------

# 15. Relation avec la Phase 1B

La Phase 1B historique a été conçue pour réduire les faux positifs et
les faux négatifs des validators d'extraction et d'action.

Le Bug Detection Layer reprend cet objectif mais élargit le périmètre.

La Phase 1B doit désormais être considérée comme un chantier de :

> **fiabilisation et d'évaluation des mécanismes de détection des
> anomalies du bot.**

Périmètre élargi :

``` text
1. Extraction
2. Action / sélection
3. CTA / navigation / transitions internes
```

Et non plus uniquement :

``` text
Extraction
Action
```

------------------------------------------------------------------------

# 16. Ce qui ne doit pas être fait

## Ne pas créer un second `dom_analyzer`

Le détecteur ne doit pas devenir un extracteur concurrent complet.

## Ne pas ajouter une cascade de fallbacks

Une multitude de règles indépendantes et difficiles à expliquer
réduirait la prédictibilité.

## Ne pas considérer chaque différence DOM comme un bug

Les règles d'interprétation historiques du core peuvent produire
volontairement une représentation différente du DOM brut.

## Ne pas considérer l'absence de navigation comme un échec CTA

Les sliders et autres transitions internes peuvent fonctionner sans
navigation classique.

## Ne pas considérer le dispatcher comme une preuve absolue

Le dispatcher peut produire un faux positif ou un faux négatif.

## Ne pas faire de l'IA un oracle unique

L'IA doit interpréter des preuves, pas inventer la vérité.

## Ne pas corriger automatiquement le core à partir d'une simple suspicion

Un `SUSPECTED` doit pouvoir alimenter l'observation sans déclencher
automatiquement une correction.

------------------------------------------------------------------------

# 17. Architecture cible

Architecture conceptuelle minimale :

``` text
                    SURVEY RÉEL
                         ↓
                    SurveyBot
                         ↓
              résultat extraction/action/CTA
                         ↓
              ┌──────────────────────┐
              │ BUG DETECTION LAYER  │
              └──────────┬───────────┘
                         ↓
             preuves / contradictions
                         ↓
             ┌───────────┼───────────┐
             ↓           ↓           ↓
           PASS      SUSPECTED   BUG_CONFIRMED
                         │           │
                         │           ↓
                         │      failure case
                         │           ↓
                         │       AutoFix
                         │
                         ↓
                  observation /
                  revue éventuelle
```

Le Bug Detection Layer reste donc **en amont** de l'AutoFix.

------------------------------------------------------------------------

# 18. Relation avec le pipeline AutoFix

Le pipeline complet visé devient :

``` text
Survey
  ↓
SurveyBot
  ↓
Bug Detection Layer
  ↓
BUG_CONFIRMED
  ↓
Failure Case
  ↓
Replay
  ↓
Diagnostic
  ↓
Sélection du contexte
  ↓
Prompt
  ↓
Agent de coding
  ↓
Patch isolé
  ↓
Validation
  ↓
Score de confiance
  ↓
Revue
  ↓
Merge
```

Le Bug Detection Layer ne remplace donc aucune phase de l'AutoFix.

Il améliore la qualité de son entrée.

------------------------------------------------------------------------

# 19. Critère de réussite du chantier

Le chantier ne sera pas considéré comme réussi simplement parce qu'un
nouveau validator détecte quelques bugs.

Il faudra démontrer progressivement :

``` text
1. vrais bugs détectés ;
2. faux positifs maîtrisés ;
3. faux négatifs identifiés et réduits ;
4. comportements normaux complexes non classés à tort comme bugs ;
5. CTA classiques correctement observés ;
6. transitions internes / sliders correctement observés ;
7. transformations historiques d'extraction non confondues avec des pertes d'information ;
8. résultats du détecteur mesurables sur un corpus de cas réels.
```

Le critère le plus important reste :

> **réduire le nombre de bugs réels qui traversent le système sans aucun
> signal.**

------------------------------------------------------------------------

# 20. Roadmap (révisée)

Principe d'ordonnancement : on mesure avant de construire (corpus avant
oracles), on commence par la famille la plus déterministe (ACTION), et on
enchaîne sur l'extraction, et termine par le CTA, qui n'a aujourd'hui
aucun chemin de capture (voir §20 quinquies).

``` text
BDL-0 (FAIT) → BDL-1 (CLÔTURÉ) → BDL-2 → BDL-3 (ACTION, CLOS) → BDL-4 (EXTRACTION, CLOS)
                         → BDL-5 (CTA : observabilité v1, CLOS) → BDL-5 v2 (oracle CTA) → BDL-6 → BDL-7
                         → BDL-8 (optionnel) → BDL-9 (retrait des règles)
```

## BDL-0 --- Cartographie + taxonomie minimale

**Statut : FAIT (2026-10-11)**

Livrables produits en lecture seule : un inventaire des signaux et des
règles, puis un livrable de vérifications préalables et de recensement du
corpus. Constats principaux consignés en §20 quinquies.

Fusion des anciennes BDL-0 (cartographie) et BDL-1 (taxonomie) : la
taxonomie découle directement de l'inventaire des signaux existants.

Inventorier les signaux déjà disponibles dans :

-   `question_block_validator.py`
-   `action_validator.py`
-   `failure_recorder.py`
-   `page_snapshot.py`
-   `browser_capsule.py`
-   `action_dispatcher.py`
-   `cta_handler.py`
-   `dom_analyzer.py`
-   générateur de prompts et représentation des `question_blocks`.

Livrable (un fichier Markdown d'inventaire, aucune modification du code) :

1.  tableau des signaux existants (producteur, ce qu'il prouve réellement,
    famille, persisté ou non dans les artefacts d'un failure case) ;
2.  artefacts disponibles / manquants en entrée d'un oracle, par famille ;
3.  signaux trompeurs comme preuve (ex. succès/échec du dispatcher) ;
4.  taxonomie minimale et stable par famille (EXTRACTION / ACTION / CTA) ;
5.  lacunes d'observabilité priorisées : ACTION, puis CTA, puis EXTRACTION ;
6.  **inventaire des règles qui altèrent volontairement l'extraction ou
    l'action** (normalisation, ignorance, regroupement, réécriture,
    filtrage, dont la règle « Autre »), recensées sans jugement :
    fichier/fonction, transformation, finalité (documentée vs déduite),
    sources/DOM déclencheurs, observabilité dans un failure case.

Objectif : ne pas reconstruire ce qui existe déjà, et rendre BDL-9
possible.

------------------------------------------------------------------------

## BDL-1 --- Contrat de représentation attendue

**Statut : CLÔTURÉ (2026-10-29) — contrat v0.5 rédigé et validé sur
son périmètre documentaire**

Livrable : `Utils/BDL1_CONTRAT_REPRESENTATION_ATTENDUE_v0.5.md`.
Le contrat définit, par `itype`, la représentation SurveyBot attendue
(voir §20 bis), indépendamment de ce que le code produit actuellement.

La clôture porte sur la définition du contrat. L'inventaire runtime sur le
corpus, les tests exhaustifs et l'évaluation empirique de la conformité
restent des travaux ultérieurs ; ils ne sont pas des prérequis à BDL-1.

------------------------------------------------------------------------

## BDL-2 --- Corpus d'évaluation et mode collecte

**Statut : 2a FAIT (2026-10-11) ; 2b IMPLÉMENTÉ (2026-10-28) et VALIDÉ en run
local (collecte réelle de plans `PASS`, voir §25 : entrées du 2026-11-04 et
du 2026-11-05) pour la famille ACTION ; la collecte EXTRACTION (BDL-4) et CTA
(BDL-5 v2) est livrée dans leurs sections respectives**

Le corpus passe AVANT les oracles. État réel constaté par l'indexation
(2a) : 38 cas répartis sur cinq emplacements non unifiés. Le dossier
`snapshots/`, hors dépôt Git, est le sur-ensemble strict des autres ; 24
cas n'existent que là (jamais promus, diagnostiqués ni classés). La
promotion vers `failure_cases/` est un geste manuel, cas par cas, sans
critère trouvé dans le code ; aucune politique automatique de rétention.

Plusieurs cas sont des captures quasi simultanées de la même page dans la
même session (vérifié par comparaison de contenu pour deux paires). Le
regroupement par provider et cible ramène les 38 cas à environ 21
situations indépendantes (estimation, non vérifiée au niveau DOM).

La vérité terrain n'est documentée que pour 4 cas (ACTION, une même
question MetrixLab). Aucun cas CTA, aucun cas où le validateur a conclu à
tort à un succès.

Conséquence : le corpus actuel est une **suite de non-régression**, pas un
benchmark. Aucun taux de precision ou de recall n'est calculable avec lui.
Le corpus de pages saines évoqué par le plan (phase 11-B) n'existe qu'à
l'état d'une copie manuelle d'un seul cas ; le mode collecte (2b) est ce
qui le constituera.

Deux volets :

-   **2a --- Index unique du corpus** : un seul fichier d'index (famille,
    provider, cible, types d'échec, verdict replay, vérité terrain
    documentée uniquement, doublons). Aucun cas déplacé ni supprimé.
-   **2b --- Mode collecte** : un flag d'environnement, activé dans les
    runs de test, qui persiste les faits runtime avant/après pour TOUS
    les plans d'actions (y compris les `PASS`). Il alimente le corpus en
    TN et en faux négatifs potentiels sans coût en production.

    *Implémentation (2026-10-28, famille ACTION uniquement)* : flag
    `SURVEY_BDL_COLLECT` (activé par défaut, `0` le désactive ; distinct de
    `SURVEY_OBSERVABILITY` qu'il suppose actif). Pour un plan jugé `PASS`,
    `meta.json`, `pass_report.json` et `action_trace.json` (faits runtime
    avant/après et mutations) sont écrits dans une racine distincte de
    `snapshots/` (`SURVEY_BDL_COLLECT_DIR`, défaut `./bdl_collect_action` ; le
    nom `./bdl_collect` employé dans les premières entrées est l'ancien nom,
    voir `failure_recorder._bdl_collect_root`), jamais
    de DOM complet ni de screenshot. Plafond de 200 cas par racine
    (`SURVEY_BDL_COLLECT_MAX`). Un `PASS` sans faits « après »
    exploitables n'est pas écrit. Le chemin d'échec existant est inchangé.
    Limites : les CTA ne passent pas par ce hook (BDL-5) ; l'extraction
    n'est pas couverte ; le surcoût de capture sur un run réel n'est pas
    mesuré (RHS-140) ; aucune annotation des `PASS` collectés n'est prévue à
    ce stade (voir §25, entrée du 2026-10-28).

    *Mise à jour (2026-12-12)* : les limites « les CTA ne passent pas par ce
    hook » et « l'extraction n'est pas couverte » sont levées par d'autres
    racines, distinctes : `bdl_collect_extraction` (BDL-4) et `bdl_collect_cta`
    (BDL-5 v2). Racine action : `./bdl_collect_action` (`/tmp/bdl_collect_action`
    hors local).

Le corpus doit aussi couvrir les sources touchées par des règles
historiques (préparation de BDL-9).

------------------------------------------------------------------------

## BDL-3 --- Oracle d'action

**Statut : CLOS (2026-11-05) — observabilité par action et oracle
d'observation livrés ; critère de clôture rempli sur la première collecte
(voir « Résultats de la première collecte ») ; clôture prononcée par
l'utilisateur sans seuil numérique (voir §25, entrée du 2026-11-05). Les
points ouverts sont listés dans « Reste ouvert après la clôture de
BDL-3 ».**

Première famille implémentée : la plus déterministe, avec une preuve
indépendante déjà disponible (faits runtime avant/après, DOM post-action).

Prérequis d'observabilité (ajouts purement additifs, sans changer le type
de retour du dispatcher ni le comportement du bot) :

-   un statut par action individuelle d'un plan (aujourd'hui seul
    l'agrégat `dispatcher_success`, un OR sur tout le plan, survit) —
    **livré** (2026-11-04) ;
-   la valeur réellement utilisée pour chaque action, après toute
    substitution (voir §20 quinquies, point 1) — **partiel** : la valeur
    préparée avant `execute_action` est persistée avec la valeur demandée ;
    la transformation interne d'une stratégie spécialisée n'est pas
    capturée ;
-   les faits runtime « après » disponibles pour l'oracle sans dépendre
    d'un échec préalable du validateur — **livré** via la collecte BDL-2b
    (`SURVEY_BDL_COLLECT`, actif seulement si l'observabilité l'est).

Ces ajouts touchent `action_dispatcher.py` : ils nécessitent une
validation explicite et un diff minimal (décision 3 du 2026-10-11,
validée).

Exploiter les états avant / après action :

``` text
dispatcher failure
≠
état attendu absent
```

et identifier les cas où le dispatcher annonce un succès non confirmé.
Le cas IFOP zip2city n'est plus un prérequis (page rare, non reproductible
à la demande) : la validation s'appuie sur les traces réelles du corpus
`bdl_collect` et sur des cas synthétiques.

*Livré (2026-11-04)* : `action_trace.json` porte, par action, `index`,
`requested_value`, `value` (valeur préparée pour le dispatcher) et
`dispatcher_action_success`, y compris sur le chemin `PASS` ; une clé
`oracle` (module `Survey/action_oracle.py`, fonction pure) donne un verdict
par action : `CONFIRMED`, `CONFIRMED_FAILURE`, `FALSE_POSITIVE`,
`FALSE_NEGATIVE` ou `INCONCLUSIVE`. Familles couvertes : radio/checkbox
(option cible cochée) et text/textarea/number (valeur présente et attendue) ;
abstention sur tout signal ambigu et sur les autres itypes. Observation
seule : aucun effet sur le bot, le validator, les `failure_cases` ni
AutoFix. Contrôle d'une trace réelle : `tools/check_bdl3_trace.py`.

*Critère de clôture de BDL-3 (décidé le 2026-11-04)* : BDL-3 est clos
quand les quatre conditions suivantes sont remplies. Ce critère mesure la
fiabilité de l'oracle ; il ne décide pas de sa promotion en détecteur
(décision séparée, voir §25).

1.  Volume : au moins 20 plans `PASS` réels collectés (`bdl_collect`), sur
    au moins 3 familles de widgets ou plateformes différentes.
2.  Revue des verdicts : tout verdict autre que `CONFIRMED` est examiné à
    la main, puis classé vrai positif ou fausse alarme, la trace
    correspondante étant conservée.
3.  Couverture : le taux d'`INCONCLUSIVE` est relevé (global, par
    itype et par motif). S'il domine (dropdown, matrix), l'oracle est jugé peu
    couvrant même sans fausse alarme, et l'extension de la couverture
    devient le chantier suivant.
4.  Échecs réels : si aucun vrai échec n'apparaît dans la collecte, les
    tests synthétiques tiennent lieu de preuve pour `FALSE_POSITIVE` et
    `FALSE_NEGATIVE`, et ce fait est consigné comme limite.

Seuils d'acceptation (taux de fausses alarmes toléré, taux
d'`INCONCLUSIVE` admissible) : jamais fixés (BDL-3 a été clos sans seuil
numérique, voir §25). Procédure : lancer le bot avec l'observabilité active (collecte
BDL-2b par défaut), puis `python tools\check_bdl3_trace.py bdl_collect_action` (le défaut du script est
encore `bdl_collect`, `tools/check_bdl3_trace.py:60` : passer la racine
explicitement) ;
la sortie donne les verdicts par trace et les totaux par itype.

*Cas connu : pages « slide » (2026-11-04)* : sur une page qui avance seule
après l'action (SPA), la vérification post-clic du dispatcher cherche
l'option dans la nouvelle page et annonce `dispatcher_reported_failure`
alors que le clic a très probablement réussi (hypothèse tirée des logs, non
prouvée). Trace `20261104_133359_action_validation_failure` : faits « après »
tous absents, mutations observées sur une autre question que la cible.
L'oracle s'abstient avec le motif `target_gone_after_action` ; ces plans
partent en `failure_cases` (donc vers AutoFix) et ne produisent jamais de
`PASS` dans `bdl_collect`. Non traité : décision après la collecte (§25).

*Résultats de la première collecte (2026-11-04)* : 51 dossiers dans
`bdl_collect` ; 47 portent un verdict d'oracle. Les 4 autres sont antérieurs
à la correction du chemin `PASS` (3 KO de `check_bdl3_trace.py`) ou à
l'oracle (1 sans clé `oracle`) : c'est attendu.

-   Verdicts, sur 137 actions : 117 `CONFIRMED`, 20 `INCONCLUSIVE`
    (15 %), aucun `FALSE_POSITIVE` ni `FALSE_NEGATIVE`.
-   Par itype : radio 65 `CONFIRMED` / 15 `INCONCLUSIVE` ; checkbox 38 / 5 ;
    text 4 / 0 ; textarea 10 / 0.
-   Motifs d'`INCONCLUSIVE` : `no_checked_state` 19, `no_matching_option` 1.
-   Origine des 20 `INCONCLUSIVE` (revue manuelle des traces) :
    carrousels de cartes (14 actions, dossiers 00029 et 00040), listes
    repliables de cartes (5 actions, 00027 et 00028), une option absente des
    faits (1 action, 00012, probablement le plafond de 20 options par cible).
-   Widgets en `div` sans état natif (`checked` nul) : l'état sélectionné
    n'apparaît que dans une classe CSS (`mx-color-selected-border`,
    `mx-card-selected`).

*Limite de capture identifiée* : sur les carrousels, les faits de tous les
groupes ont les mêmes coordonnées et affichent la même option sélectionnée,
alors que les valeurs demandées diffèrent (00029 : Q3 et Q5 demandaient
« Non », tous les groupes affichent « Oui » ; 00040 : un seul choix visible
pour 8 questions). Hypothèse : la capture mesure la diapo visible, pas la
diapo propre à chaque question. Un oracle fondé sur la classe CSS produirait
donc de faux `FALSE_POSITIVE` sur ces pages. Position retenue à ce stade :
ne pas étendre l'oracle à ce signal (gain de 5 actions sur 137 pour les
seules listes repliables, au prix d'une branche de détection
supplémentaire) ; le chantier correspondant est celui de la capture des
faits sur carrousels, hors oracle.

*État du critère de clôture* : (1) volume atteint, 47 plans `PASS` sur au
moins 3 familles de widgets (natif, cartes en carrousel, cartes en liste
repliable ; les plateformes n'ont pas été relevées dans les `meta.json`) ;
(2) les 20 verdicts non `CONFIRMED` ont été examinés : aucune fausse alarme,
mais aucun vrai échec non plus ; (3) `INCONCLUSIVE` à 15 %, ne domine pas ;
(4) aucun échec réel ne s'est produit en `PASS` : les tests synthétiques
tiennent lieu de preuve pour `FALSE_POSITIVE` et `FALSE_NEGATIVE`, ce qui
reste une limite (précision de l'oracle sur des échecs réels non mesurée).
Les seuils d'acceptation n'ont pas été fixés : BDL-3 a été clos le
2026-11-05 sans seuil numérique, par décision de l'utilisateur (§25).

*Reste ouvert après la clôture de BDL-3* (hors périmètre BDL-3, aucune
décision prise) :

-   promotion de `FALSE_POSITIVE` sur un plan `PASS` en incident enregistré
    (alimenterait `failure_cases`, donc AutoFix) ;
-   faux échecs des pages « slide » (le dispatcher annonce un échec alors que
    la cible a disparu après l'action) ;
-   capture des faits sur les carrousels (faits identiques d'un groupe à
    l'autre) ;
-   valeur finale appliquée après transformation interne d'`execute_action`,
    non capturée ;
-   couverture des dropdown et matrix ;
-   précision de l'oracle sur des échecs réels, non mesurée (seuls des cas
    synthétiques couvrent `FALSE_POSITIVE` et `FALSE_NEGATIVE`) ;
-   ambiguïtés possibles : checkbox décochée après un succès annoncé, champ
    texte vide après un succès annoncé.

------------------------------------------------------------------------

## BDL-4 --- Oracle d'extraction

**Statut : CLOS (2026-11-16) — trace des règles, collecte des extractions et
oracle d'observation livrés ; annotation et mesure faites sur 26 pages
(critères C1 à C6, voir étape 4) ; clôture prononcée par l'utilisateur sans
seuil de précision ni de rappel (voir §25, entrée du 2026-11-16). Les points
ouverts sont listés dans « Reste ouvert après la clôture de BDL-4 ».**

Deuxième famille. Plus exposée aux faux positifs que l'action (règles
historiques de représentation), donc jugée par rapport au contrat de
BDL-1. Ajouter des signaux indépendants pour détecter les contradictions
FORTES entre DOM observable et représentation SurveyBot, sans transformer
l'oracle en second extracteur.

Prérequis désormais implémentés :
- Trace passive des déclenchements de règles.
- Collecte des extractions réussies, avec leur trace de règles.

L'audit initial est terminé. Le mode collecte permet de constituer un corpus d'extractions `PASS`, indépendamment d'un échec du validateur.
L'oracle minimal (étape 3) et la mesure (étape 4) sont livrés ; résultat : l'oracle structurel v1 ne déclenche aucun signal sur le corpus collecté.

### Étape 1 — Trace passive des déclenchements de règles

**Statut : IMPLÉMENTÉ ET VALIDÉ**

Le module `Survey/extraction_rule_trace.py` fournit une trace passive des déclenchements de règles d'extraction. Les événements sont enregistrés avec les informations nécessaires à leur identification et à leur exploitation.

API disponible :
- `note_rule(rule_id, effect, ref, count)` : enregistre un événement.
- `drain()` : récupère et vide les événements accumulés.
- `count_events()` : expose le nombre d'événements enregistrés.

La trace est passive : elle ne modifie pas le résultat fonctionnel de
l'extraction. Elle permet notamment de distinguer un élément absent d'un élément retiré ou absorbé par une règle identifiée.

### Étape 2 — Persister la trace avec les blocs (hors DOM)

**Statut : IMPLÉMENTÉ — COLLECTE VALIDÉE EN MODE ATTACH**

Le mécanisme de collecte des extractions réussies est désormais opérationnel.

Fichiers concernés :
- `Survey/page_snapshot.py` : déclenchement de la collecte après extraction.
- `Survey/failure_recorder.py` : persistance des extractions collectées et
  gestion de l'échantillonnage.- `Survey/extraction_rule_trace.py` : fourniture des événements de règles.

La collecte a été vérifiée lors d'un run en mode attach :
- Une extraction radio a été collectée.
- Le fichier de collecte a été créé dans `bdl_collect_extraction`.
- La collecte contient le bloc extrait et un événement de règle
  `aux_text_choice_group`, avec l'effet `removed`.
- La collecte d'action existante a également continué à fonctionner.

Échantillonnage :
- `SURVEY_BDL_EXTRACT_SAMPLE` contrôle la fréquence de collecte.
- La valeur `1` force la collecte de chaque page éligible.
- Lorsqu'une page est écartée par l'échantillonnage, une trace explicite
  permet désormais d'identifier cette exclusion.
- Les pages collectées ne génèrent pas de log d'exclusion supplémentaire.

Le plafond de collecte reste fixé à 200 éléments.

**Validation :** collecte effective confirmée en mode attach avec
`SURVEY_BDL_EXTRACT_SAMPLE=1`.

### Étape 3 — Oracle d'extraction minimal (`Survey/extraction_oracle.py`)

**Statut : IMPLÉMENTÉE — VALIDÉE EN CONDITION RÉELLE (collecte de 26 pages)**

Fonction pure sur le JSON de l'étape 2, calquée sur `action_oracle.py` :
`PASS / SUSPECTED / BUG_CONFIRMED / INCONCLUSIVE`, version, un seul signal par famille, abstention par défaut.
Branchée dans `failure_recorder.record_collected_extraction` (clé `oracle`, calculée avant la troncature par budget). La collecte écrit désormais `options_count` (total réel d'options).

Signaux v1 (liste fermée) :
- options vides (radio/checkbox) : `BUG_CONFIRMED` ;
- limites incohérentes (`min_select > max_select`, checkbox `max_select` > nombre d'options) : `BUG_CONFIRMED` ;
- `max_select>1` sur radio : `SUSPECTED` ;
- options dupliquées : `SUSPECTED` ;
- `options` non vides sur text/textarea/number : `SUSPECTED` ;
- `itype` hors contrat : `INCONCLUSIVE` (`undocumented_itype`).

Abstentions (`INCONCLUSIVE`) : `itype` absent, dropdown / select / select_rps / matrix / button, blocs partageant un même `group_key`.

**Écriture dans le JSON collecté uniquement** : ne modifie ni le validateur, ni `failure_cases`, ni AutoFix.

**Mesurable :** distribution des verdicts sur le corpus collecté ; revue manuelle de 100 % des `SUSPECTED`.

### Étape 4 — Annotation et mesure

**Statut : RÉALISÉE (avec réserves)**

Outil : `tools/bdl4_measure.py` (`template` et `report`). Critères de clôture figés avant l'implémentation.

| Critère | Résultat |
|---|---|
| C1 couverture | OK : 26 pages annotées, 23 effectives (max 3 par hôte), 9 hôtes, 4 itypes requis |
| C2 `BUG_CONFIRMED` : 0 faux positif | OK **à vide** (0 déclenchement sur 47 blocs) |
| C3 `SUSPECTED` revus à 100 % | OK **à vide** (0 déclenchement) |
| C4 angle mort (informatif) | 1 cas : radio dont la question extraite est l'identifiant interne `qHab` (`online.ssisurveys.com`, Confirmit/Wix), verdict `PASS`, vérité `BAD` |
| C5 tri des signalements BDL-1 (11 au 2026-11-16) | 2 vrais bugs probables (`choice_without_options`, Qualtrics, même page) ; 2 vrais bugs d'extraction non visibles par l'oracle (`missing_block`, Focaldata et Panelia) ; 7 sans objet (`no_blocks_found`, dont 2 confirmés par annotation, 5 non vérifiés) |
| C6 fixtures réelles | `tests/test_extraction_oracle_real_fixtures.py` |

Distribution sur le corpus collecté : 43 `PASS`, 4 `INCONCLUSIVE` (matrix, `unsupported_itype`), 0 `SUSPECTED`, 0 `BUG_CONFIRMED`.

*Reste ouvert après la clôture de BDL-4* (hors périmètre BDL-4, aucune décision prise) :

-   précision des règles non démontrée : aucun déclenchement sur le corpus
    collecté ; seul élément réel, `choice_without_options` se déclencherait
    sur les 2 snapshots Qualtrics historiques ;
-   rappel de l'oracle sur les erreurs réelles : 0/1 sur la collecte ; il ne
    voit ni les erreurs de texte de question ni les blocs manquants ;
-   comparaison au DOM (oracle de contenu) ou règle ciblée « texte de
    question = identifiant interne » : non décidée, un seul cas observé ;
-   extracteur Confirmit/Wix : prend `div.title` (identifiant `qHab`) au lieu
    de `h1.qtext` ; correction à traiter par le flux normal de correction de
    bug, hors BDL ;
-   5 signalements `no_blocks_found` non vérifiés sur DOM ;
-   couverture dropdown, matrix, button : abstention ;
-   échantillon de 26 pages : aucune mesure de rappel possible.



------------------------------------------------------------------------

## BDL-5 --- CTA : observabilité v1

**Statut : CLOS (2026-11-17) — périmètre v1 réduit (décision 2 du 2026-10-11) livré : trace CTA passive en mémoire, couverture déclarée, tests de non-régression ; aucun oracle ni failure case (hors périmètre v1). Clôture prononcée par l'utilisateur sans mesure en run réel (voir §25, entrée du 2026-11-17). Les points ouverts sont listés dans « Reste ouvert après la clôture de BDL-5 ».**

Il n'existe aujourd'hui aucun chemin de capture pour un échec CTA : ni
stage dédié, ni hook d'observation (voir §20 quinquies, point 3). Un oracle
CTA suppose donc d'abord une infrastructure.

Périmètre v1 : un résultat CTA structuré, conservé en mémoire, sans
oracle ni failure case tant qu'un hook d'observation n'existe pas.
Contenu à couvrir : plusieurs modèles de CTA, CTA texte / icône /
structurels, iframes, navigation classique, transitions internes,
sliders, `CTA_INTERCEPT_ONLY`.

Règle cible de l'oracle (liste fermée de signaux, voir §20 quater) :
l'absence de tous les signaux produit `SUSPECTED`, jamais
`BUG_CONFIRMED`, sauf CTA introuvable alors qu'un bouton de type CTA est
visible. En mode `CTA_INTERCEPT_ONLY`, l'absence de navigation donne
`PASS` *(obsolète : voir BDL-5 v2, décision du 2026-11-18)*.

Point à neutraliser avant de bâtir dessus : `_did_progress` retourne
`True` sans aucun signal réel quand les marqueurs avant et après sont
tous deux vides (faux positif construit par conception).

**Audit en lecture seule (2026-11-17)** — constats (`[V]` = vérifié dans le code) :

-   `_click_with_intercept` est le point de passage commun des clics CTA de
    `cta_handler.py` (une trentaine de sites d'appel internes) ; les
    fonctions publiques le résolvent par lookup global du module `[V]`.
-   Cinq clics contournent ce point de passage `[V]` : repli JS de
    `click_button_by_text`, `_dismiss_blocking_overlays`, clic natif du
    motif Askia, clic JS du motif cardsort, `try_click_qps_skip_to_survey`
    (simulé sous `CTA_INTERCEPT_ONLY`). Les chemins CTA propres à
    `survey_executor.py` et `action_dispatcher.py` gèrent leur propre
    `CTA_INTERCEPT_ONLY` et n'appellent pas `cta_handler`.
-   `_did_progress` a trois voies vers `True` sans preuve de progression :
    (a) marqueurs vides des deux côtés (frein anti-double-clic) ;
    (b) marqueur « après » vide alors que « avant » est exploitable ;
    (c) `qNodes` valant 0 confondu avec -1 (`int(x or -1)`).
    Neutraliser le booléen runtime ajouterait des re-clics réels (budget
    actuel : 1 clic + 1 re-clic) ; il est donc resté inchangé en v1.
-   `arm_interceptor` retourne `True` même quand le JS d'armement a échoué ;
    seul `_probe_interceptor_state` donne l'état réel `[V]`.
-   Le marqueur de progression (`_dom_progress_marker`) ne porte pas de signal
    « document » : le signal de la liste fermée v1 est lu séparément.
-   Aucun test n'existait sur `cta_handler.py`, `_did_progress` ni
    `_click_with_intercept`.

**Décisions validées par l'utilisateur (2026-11-17)** :

1.  Point d'insertion : enveloppe de `_click_with_intercept` posée depuis
    `page_snapshot.py` (zéro diff dans `cta_handler.py`), pas d'appels
    insérés dans les corps de `cta_handler.py`.
2.  Booléen runtime de `_did_progress` inchangé en v1 ; la trace expose
    `marker_status` et `signals_changed`, jamais le booléen comme preuve.
3.  Signal « document » : lecture indépendante dans l'enveloppe
    (`performance.timeOrigin`, sans écriture dans la page), sans modifier
    `_dom_progress_marker`.
4.  Couverture : v1 sur le chemin commun avec compteur `unobserved_path`
    (pas d'extension aux contournements internes).
5.  Flag distinct `SURVEY_BDL_CTA_TRACE` (défaut `1`, subordonné à
    l'observabilité), séparé des flags de collecte action et extraction.

**Livré** (`cta_handler.py` n'est pas modifié) :

| Étape | Contenu | Fichiers |
|---|---|---|
| 1 — trace CTA passive | un événement par clic passant par `_click_with_intercept` : cible, mode, appelant, retour, `marker_status` (`ok`, `empty_before`, `empty_after`, `both_empty`, `not_collected`), `signals_changed` (liste fermée : `url`, `doc`, `txt`, `qNodes`, `notifSig`, `progGridSig`), rapport d'interception en mode `CTA_INTERCEPT_ONLY` ; buffer thread-local borné (200), en mémoire seule, sans I/O | `Survey/cta_trace.py`, `Survey/page_snapshot.py` (`_install_cta_observer`) |
| 2 — couverture déclarée | classement de chaque appel de plus haut niveau des 10 fonctions publiques en `observed` / `unobserved_path` / `no_click` / `raised` ; compteurs par fonction, détails des seuls `unobserved_path` (anneau de 50) ; rebind des modules ayant importé ces fonctions par valeur (indépendant de l'ordre d'import) ; API `coverage()` / `drain_coverage()` | `Survey/cta_trace.py`, `Survey/page_snapshot.py` (`_install_cta_coverage_observer`) |
| 3 — non-régression | comportement actuel de `cta_handler.py` figé : tableau de vérité de `_did_progress` (trois comportements discutables marqués « PIN »), marqueur, budget de re-clic, mode `CTA_INTERCEPT_ONLY`, transparence de l'enveloppe sur la vraie fonction, absence de dépendance de `cta_handler.py` vers la couche BDL | `tests/test_bdl5_cta_handler_nonregression.py` (35 tests) |

Tests ajoutés : `tests/test_bdl5_cta_trace.py` (27), `tests/test_bdl5_cta_coverage.py`
(16) et `tests/test_bdl5_cta_handler_nonregression.py` (35). Suite complète :
358 réussites, 12 échecs préexistants inchangés. Contrôle de mutation sur
`cta_handler.py` (quatre modifications volontaires, restaurées) : toutes
détectées par les tests de l'étape 3.

**Limites connues de la v1** :

-   un appel qui mélange un clic tracé et un clic natif est classé
    `observed` ; les compteurs `unobserved_path` sont une borne basse ;
-   un clic natif suivi d'un retour faux est classé `no_click` ;
-   les chemins CTA propres à `survey_executor.py` et `action_dispatcher.py`
    restent invisibles, y compris pour les compteurs ;
-   rien ne consomme encore le buffer ni les compteurs (pas de persistance) ;
-   aucun oracle CTA : la règle cible du début de cette section n'est pas
    implémentée.

*Reste ouvert après la clôture de BDL-5* (hors périmètre BDL-5, aucune décision prise) :

-   aucune mesure en run réel : fréquence des marqueurs `both_empty` /
    `empty_after`, proportion d'appels `unobserved_path`, comportement sous
    `CTA_INTERCEPT_ONLY` et en mode normal avec `LOG_LEVEL=DEBUG` ;
-   comportement identique avec et sans `SURVEY_BDL_CTA_TRACE=0` : vérifié
    par tests synthétiques seulement ;
-   coût de l'`evaluate` d'après-clic lorsque le clic déclenche une vraie
    navigation : non mesuré ;
-   ordre d'installation de l'enveloppe par rapport au premier CTA d'un
    parcours : couvert par l'installation à l'import et par le rebind, non
    validé en run réel ;
-   `_did_progress` : les trois voies sans preuve restent actives ; toute
    correction est une décision séparée avec validation explicite et
    modification des tests « PIN » dans le même patch ;
-   signal « document » absent du marqueur de progression du runtime ;
-   chemins CTA de `survey_executor.py` et `action_dispatcher.py` : non
    couverts ;
-   consommateur de `drain()` / `drain_coverage()` et persistance éventuelle :
    non décidés ;
-   oracle CTA et failure case : *(situation à la clôture de v1, 2026-11-17)*
    non commencés ; l'oracle CTA minimal est livré depuis (BDL-5 v2, étape 2)
    et son verdict est écrit dans le JSONL de collecte ; aucun failure case
    CTA n'existe. L'absence de corpus CTA annoté interdit encore toute mesure
    de précision ou de rappel (voir BDL-5 v2 étape 3, puis BDL-6).

------------------------------------------------------------------------

## BDL-5 v2 --- Oracle CTA

**Statut : EN COURS (2026-12-12) — étape 1 (collecte, 2026-11-18), étape 2 (oracle minimal, `Survey/cta_oracle.py`, 2026-11-22) et étape 3 (outil de mesure `tools/bdl5_measure.py`, 2026-12-12) LIVRÉES ; l'oracle est câblé dans la collecte (champ `oracle` du JSONL). Reste à faire : annoter le corpus réel (`bdl5_cta_annotations.csv` ne contient que l'en-tête), lancer `report`, puis décider du gel des règles — voir journal du 2026-12-12.**

BDL-5 v1 a livré l'observabilité (trace passive et couverture déclarée) ; le
périmètre v1 excluait explicitement l'oracle. La v2 construit cet oracle pour
que BDL-6 puisse mesurer les trois familles (ACTION, EXTRACTION, CTA).

Premier cas réel de la trace (2026-11-17, `eu.surveyme.online`) : CTA
`div#next_button` via `try_click_navigation_cta`, mode normal, `marker_status=ok`,
signaux changés `url`, `doc`, `txt`, `qNodes`. C'est un cas de la branche
`PASS` ; aucun cas `both_empty`, `empty_after`, `unobserved_path`, `no_click`
ni sans signal n'est encore observé : ce sont eux qui valideront ou non les
règles ci-dessous.

**Audit en lecture seule (2026-11-18)** — constats (`[V]` = vérifié dans le code) :

-   En prod, `SURVEY_OBSERVABILITY` vaut `0` et `RUN_ENV` vaut `prod` par
    défaut : la trace CTA n'est pas installée en prod sans activation
    explicite. Le défaut `1` de `SURVEY_BDL_CTA_TRACE` n'est effectif qu'en
    local ou en attach ; la flotte ne produira rien tant que la collecte
    n'est pas activée machine par machine `[V]`.
-   Le hook `after_dom_analyze` (point de vidage de l'extraction) est appelé
    depuis 4 sites de `survey_executor.py` ; le clic CTA de fin de page a lieu
    après le dernier vidage du tour `[V]`. Une unité « page » vidée au snapshot
    serait décalée d'un cran et ne viderait jamais le dernier clic d'un survey.
-   Les URLs de l'événement (`page_before`, `page_after`, marqueurs) ne sont
    pas assainies, alors que la collecte d'extraction retire query et
    fragment `[V]`.
-   Flux mono-thread côté survey : le buffer thread-local est sûr `[V]`.
-   Les collectes existantes écrivent un dossier par cas, plafonné à 200 par
    racine, puis suspendent définitivement la collecte : biais vers les
    premiers surveys d'une machine `[V]`.
-   `notifSig` ne cible que le sélecteur `.siteNotification.error|success|warning`
    (un seul gabarit de plateforme) et concatène classe et message sans
    indiquer si le clic a réussi : signal faible `[V]`.
-   Le signal `url` est `location.href` complet (query et fragment inclus) : sa
    fiabilité comme signal fort ne se vérifie pas sans corpus `[NV]`.
-   `CTA_INTERCEPT_ONLY` est « confirmé = 0 en prod » (décisions de déploiement
    bare-metal) `[V]` ; les constats sur le rapport d'interception et le retour
    de fonction sous ce mode sont sans objet pour l'oracle.

**Décisions validées par l'utilisateur (2026-11-18)** :

1.  Le mode `CTA_INTERCEPT_ONLY` est jugé obsolète dans le projet : l'oracle
    l'ignore et la collecte ne persiste pas les événements `mode=intercept`.
    Le support intercept déjà livré dans la trace (v1) est conservé tel quel,
    sans coût, et sera retiré quand le mode sera supprimé du projet.
2.  Unité de collecte : l'événement (un clic), persisté à sa création par
    l'enveloppe de `cta_trace.py` (import paresseux, erreurs absorbées), une
    ligne JSON par événement, un fichier par processus. `cta_handler.py` reste
    à zéro diff. Pas de vidage au snapshot ni de consommation de `drain()`.
3.  Couverture : les enregistrements `unobserved_path` sont persistés tels
    quels, sans URL ni `evaluate` supplémentaire, uniquement pour le calcul de
    couverture de BDL-6 ; l'oracle ne les juge pas. Les compteurs `no_click`
    restent en mémoire.
4.  Règles de départ de l'oracle (tableau ci-dessous), **hypothèse à geler
    après quelques jours de corpus réel**, pas une décision définitive.
5.  Assainissement des URLs avant écriture (query et fragment retirés ; les
    signaux sont calculés avant), plafond en octets du fichier sans
    échantillonnage, flag distinct `SURVEY_BDL_CTA_COLLECT` (racine
    `bdl_collect_cta`, subordonné à l'observabilité).
6.  La règle du template des prompts Claude Code qui conditionnait les patchs
    CTA à `CTA_INTERCEPT_ONLY` est retirée.

Découpage retenu, sur le modèle de BDL-4 (collecte, oracle, mesure) :

1.  **Collecte.** `record_collected_cta(event)` dans `failure_recorder.py`,
    appelé depuis l'enveloppe de `cta_trace.py` ; persiste aussi les
    `unobserved_path` ; flag, assainissement et plafond ci-dessus ; tests
    dédiés. Corpus mutualisé avec BDL-6.
2.  **Oracle d'observation minimal.** LIVRÉ (2026-11-22), par anticipation sur
    le plan initial (« après collecte réelle ») — voir journal du 2026-11-22.
    Câblé le 2026-12-12 dans `failure_recorder.record_collected_cta` : pour
    chaque ligne `kind="click"`, le verdict est écrit sous la clé `oracle`
    (additif, erreurs absorbées, aucun effet sur le clic ni sur AutoFix). Le
    signal `qcRadioSig` (carrousel Qualtrics RADIO Matrix/Likert, commit
    4240a59) est désormais dans `cta_trace.SIGNALS` et classé signal faible
    par l'oracle.
    Fonction pure `evaluate_cta_click` sur un enregistrement (§20 quater),
    module `Survey/cta_oracle.py`, même forme de verdict que
    `extraction_oracle` (`PASS`, `SUSPECTED`, `INCONCLUSIVE`, `reason`). Il
    n'appelle jamais le navigateur et ne lit jamais le booléen `_did_progress`
    ni le seul retour de la fonction de clic comme preuve de progression : il
    lit `marker_status` et `signals_changed`. Tests (`tests/test_bdl5_cta_oracle.py`)
    sur des fixtures synthétiques au format exact persisté, aucun corpus réel
    n'étant encore disponible.
3.  **Annotation et mesure.** OUTIL LIVRÉ (2026-12-12) : `tools/bdl5_measure.py`
    (lecture seule ; commandes `report` et `worklist` ; clé d'enregistrement =
    empreinte sha256 du JSON canonique ; vocabulaire `truth` : `clic_reussi`,
    `clic_rate`, `hors_perimetre`, `indetermine`), tests
    `tests/test_bdl5_measure.py`. NON FAIT : l'annotation du corpus réel
    (`bdl5_cta_annotations.csv` vide) et donc toute mesure chiffrée. Couverture
    visée : CTA texte, icône, structurels, iframes, navigation classique,
    transitions internes, sliders.

Règles de départ — **hypothèse à valider sur corpus** (elles remplacent la
proposition du 2026-11-17 et prolongent la règle cible de §20 quater) :

| Événement de clic (mode normal) | Verdict proposé |
|---|---|
| au moins un signal fort (`url`, `doc`, `qNodes`) | `PASS` |
| signaux faibles seuls (`txt`, `notifSig`, `progGridSig`, `qcRadioSig`) | `INCONCLUSIVE` |
| `marker_status=ok`, aucun signal | `SUSPECTED` |
| `marker_status` différent de `ok`, aucun signal | `INCONCLUSIVE` |
| exception levée par la fonction de clic | `INCONCLUSIVE` |
| CTA introuvable alors qu'un bouton CTA est visible | `BUG_CONFIRMED`, hors première version (exige une sonde de visibilité absente de la v1) |

Justification du durcissement : un clic raté qui affiche une erreur change
`txt` et/ou `notifSig` comme un clic réussi ; compter ces signaux comme `PASS`
produirait des faux négatifs par construction. `qNodes` est gardé « fort » pour
rester dans la liste fermée de §20 quater, mais il varie aussi sur les sliders
et les questions révélées dynamiquement : hypothèse à tester sur corpus. Les
cas à signaux faibles seuls restent `INCONCLUSIVE` tant que le corpus ne dit
pas lesquels sont fiables.

Principes qui s'appliquent : l'absence de navigation n'est pas un échec CTA
(§16) ; un `SUSPECTED` n'est jamais promu automatiquement, ne déclenche jamais
d'AutoFix et est relu (§20 quater, BDL-7). Les sliders et transitions
internes hors GridProgressive peuvent produire des `SUSPECTED` sans bug : la
relecture humaine est donc la seule validation de ces cas. L'oracle ne juge que
des événements de clic : sans événement, il n'y a pas de verdict (jamais
`PASS`).

Angle mort conservé et déclaré, non étendu en v2 : les chemins CTA propres à
`survey_executor.py` et `action_dispatcher.py` restent invisibles et
n'apparaissent pas dans les compteurs de couverture. Le signal indépendant
`redirect_watcher.wait_for_navigation_or_dom_change` existe dans l'executor
mais hors trace ; le récupérer demanderait de toucher le flux de l'executor,
ce qui augmenterait la complexité sans gain de prévisibilité.

Reste ouvert (non vérifié) : chemin de remontée du corpus de la flotte vers la
machine de développement (seul `bdl4_measure` lit un dossier local ;
`upload_fleet_cases` concerne les failure cases) ; sensibilité du signal `url`
aux paramètres de query qui changent sans navigation ; le corpus sera
presque entièrement `PASS` : les faux négatifs ne se verront que par
l'échantillonnage de BDL-7.

Hors périmètre de la v2 : correction du booléen de `_did_progress` (décision
séparée, tests « PIN » à modifier dans le même patch), failure case et
AutoFix, `BUG_CONFIRMED` de la première version, suppression du mode
`CTA_INTERCEPT_ONLY` du code. Pas de seuil de précision ni de rappel fixé a
priori ; une clôture sans seuil reste possible si elle est décidée
explicitement (comme pour BDL-3 et BDL-4).

------------------------------------------------------------------------

## BDL-6 --- Mesure de qualité

**Statut : APRÈS BDL-5 v2 (décision du 2026-11-17) — mesure sur les trois familles (ACTION, EXTRACTION, CTA) ; le cadrage en lecture seule démarre une fois la collecte CTA disponible (décisions à prendre avant tout code : vérité de référence, seuils, taille d'échantillon)**

Mesurer progressivement :

``` text
precision
recall
false positive rate
false negative rate
```

avec une attention particulière au taux de faux négatifs. Les seuils
atteints conditionnent le lancement de BDL-9.

------------------------------------------------------------------------

## BDL-7 --- Échantillonnage des PASS

**Statut : À FAIRE**

Vérification humaine limitée sur un échantillon de `PASS` pour rechercher
les bugs silencieux.

``` text
ne plus dépendre uniquement des bugs que l'humain a déjà vus.
```

------------------------------------------------------------------------

## BDL-8 --- IA d'interprétation éventuelle

**Statut : OPTIONNEL / APRÈS VALIDATION DU SOCLE**

N'envisager une IA spécialisée que si les signaux déterministes laissent
un volume significatif de cas ambigus. L'IA reçoit des preuves
structurées et produit une interprétation, elle ne devient pas l'oracle
unique.

------------------------------------------------------------------------

## BDL-9 --- Retrait des règles parasites

**Statut : LONG TERME / APRÈS BDL-2 et BDL-6**

Prérequis : corpus (BDL-2), mesure de qualité (BDL-6) et contrat de
représentation attendue (BDL-1) en place.

Un retrait = une règle, une preuve par replay avec / sans, une validation
explicite. Procédure détaillée en §20 ter.

------------------------------------------------------------------------

# 20 bis. Contrat de représentation attendue

Pour juger qu'une règle historique est « parasite », ou qu'une
représentation est « incorrecte », il faut savoir ce que l'extraction
DEVRAIT produire. Tant que ce choix reste implicite et enfoui dans le
code, l'oracle ne peut pas être indépendant : il risquerait de tolérer des
écarts uniquement parce que des règles les produisent (circularité).

Décision : rédiger une courte spécification, par `itype`, de la
représentation attendue (ex. pour « Autre » : l'option et son champ texte
associé sont-ils exposés ou absorbés ?).

Propriétés du contrat :

-   court, stable, versionné ;
-   situé hors du core (il ne dépend pas de l'implémentation) ;
-   source de vérité pour l'oracle d'extraction (BDL-4) et pour le
    classement des règles historiques (BDL-9) ;
-   toute décision de produit (ce que le modèle de réponse doit voir)
    y est explicite, et non cachée dans une règle.

Classement des règles historiques par rapport au contrat :

``` text
conforme au contrat                     → conservée
contournement d'un ancien bug           → candidate au retrait
contradiction avec le contrat           → retrait ou décision produit
incertaine                              → conservée, à réévaluer
```

------------------------------------------------------------------------

# 20 ter. Retrait des règles parasites (cap long terme)

Cap : à moyen ou long terme, le Bug Detection Layer doit permettre de
retirer en sécurité les règles historiques qui altèrent l'extraction ou
l'action (règle « Autre » et autres) lorsqu'elles sont obsolètes ou
parasites.

Précision de rôle : le BDL ne remplace pas ces règles, il rend leur
suppression évaluable. Il détecte, il ne produit rien. Une règle de
normalisation volontaire (éviter de polluer le prompt du modèle de
réponse) n'est pas un bug.

Conflit à gérer avec la règle projet « zéro modification d'extracteur
existant » : supprimer une règle est une modification d'un existant. Le
retrait suit donc une procédure d'exception explicite et rare.

Procédure :

``` text
1. Inventaire des règles qui altèrent extraction/action (BDL-0, point 6)
2. Classement par rapport au contrat de représentation (§20 bis)
3. Couverture corpus : pas de cas réels sur les sources concernées
   → pas de retrait
4. Replay hors ligne du corpus AVEC et SANS la règle, comparaison des
   verdicts de l'oracle
5. Retrait uniquement si aucune régression ; une règle par patch ;
   diff minimal ; validation explicite avant patch
6. Adoption humaine du retrait, puis mise à jour de la mémoire des
   extracteurs et de la baseline d'intégrité (l'agent qui écrit le patch
   ne met jamais lui-même la baseline à jour)
```

Un retrait de fonction protégée apparaît comme un changement attendu
pour le contrôle d'intégrité : la décision d'adoption précède toute
actualisation de la baseline.

Ordre de retrait : d'abord les règles à faible risque et bien couvertes
par le corpus. La règle « Autre » viendra probablement tard car elle
touche beaucoup de sources.

------------------------------------------------------------------------

# 20 quater. Décisions d'architecture complémentaires

## Oracle = fonction pure sur artefacts capturés

L'oracle prend en entrée des artefacts déjà capturés (DOM avant/après,
résultat du bot, état du CTA) et renvoie un verdict avec ses preuves. Il
n'appelle jamais le navigateur. Conséquences :

-   rejouable hors ligne sur le corpus, donc mesurable ;
-   observation passive garantie ;
-   aucun coût navigateur supplémentaire dans le flux normal.

Forme de sortie conceptuelle : `famille, niveau, preuves[], règle`.

## Devenir d'un SUSPECTED

Pour la v1 : aucune promotion automatique. Les `SUSPECTED` sont
journalisés et relus lors de l'échantillonnage (BDL-7). Une promotion par
récurrence ajouterait des branches avant d'avoir des données. Un
`SUSPECTED` ne déclenche jamais d'AutoFix.

## CTA : signaux de changement en liste fermée (v1)

Signaux : URL, document, empreinte du conteneur principal, indicateur de
page. Absence de tous les signaux → `SUSPECTED`. `BUG_CONFIRMED`
uniquement si le CTA est introuvable alors qu'un bouton de type CTA est
visible. *(Obsolète depuis le 2026-11-18 : le mode `CTA_INTERCEPT_ONLY`
est jugé obsolète dans le projet et ignoré par l'oracle CTA ; voir
BDL-5 v2. La règle « absence de navigation = `PASS` » sous ce mode n'est
plus applicable.)*

------------------------------------------------------------------------

# 20 quinquies. Constats de la phase BDL-0 (2026-10-11)

## 1. Substitution silencieuse de la valeur de réponse

`_sanitize_instruction_with_page_context` (`action_dispatcher.py`) peut
remplacer la valeur de réponse elle-même avant la recherche de l'élément,
dans le chemin de repli historique (radio, checkbox, dropdown). La valeur
substituée reste locale à l'appel : seule la valeur demandée est
persistée dans les artefacts.

Conséquences pour le BDL :

-   un oracle d'action doit comparer l'état observé à la valeur
    RÉELLEMENT utilisée, sinon il produit de faux signaux ;
-   c'est une règle de politique de réponse, pas d'extraction : elle ne
    relève ni de BDL-9 ni du contrat de représentation ; le BDL se
    contente de l'observer ;
-   deux coquilles dans ses listes de mots (`prfère`, `rgulièrement`)
    empêchent ces entrées de correspondre : bug latent à traiter
    séparément, hors BDL.

*Mise à jour (2026-11-04)* : la valeur demandée (`requested_value`) et la
valeur transmise à `execute_action` (`value`) sont désormais persistées par
action dans `action_trace.json`. La substitution décrite ci-dessus
s'applique à l'intérieur d'`execute_action`, après ce point d'observation :
elle n'est donc pas capturée. L'oracle teste les deux valeurs et s'abstient
si aucune ne correspond à une option ou à une valeur observée.

## 2. Code non intégré

`question_block_analyzer.py` n'est importé ni appelé nulle part dans le
dépôt (code, tests, outils). Une seule forme de bloc circule dans le
pipeline réel : le `dict` issu de `analyze_dom`. Le BDL ne doit pas
s'appuyer sur ce module. Sa suppression éventuelle est une décision
indépendante.

## 3. Absence de chemin de capture CTA

Les clics CTA sont appelés depuis `survey_executor.py` et depuis des
handlers d'écran, en dehors de `execute_actions_plan`. Les deux seuls
observateurs de la phase 1A (extraction et action) ne les voient donc
jamais. Aucun stage `cta` n'existe dans le vocabulaire des failure cases.

## 4. Artefacts conditionnés à l'échec

Les artefacts avant/après ne sont écrits que si le validateur a déjà
conclu à un échec. Un oracle placé après le validateur ne peut donc pas
voir les bugs que celui-ci a validés à tort. Le corpus actuel est lui
aussi biaisé : il ne contient que des cas déjà signalés.

## 5. Coût de la capture

Déjà payé à chaque exécution de plan : environ 42 appels navigateur (une
capture DOM, jusqu'à 40 `evaluate()` de faits runtime non batchés, un
observateur de mutations). La partie lourde ne doit rester réservée qu'aux
échecs : jusqu'à environ 12 MiB, environ 180 appels CDP, jusqu'à 6 s
d'attente bloquante. Pour l'oracle d'action, les faits runtime avant/après
suffisent. Rendre la capture « après » inconditionnelle ajoute environ 40
appels ; le batch de ces appels est une optimisation séparée.

## 6. Règles historiques (rappel pour BDL-9)

-   La règle « Autre » est en réalité une famille d'au moins quatre
    règles (détection inline, élagage FocusVision, élagage générique
    trailing, opt-out companion).
-   La plupart des règles d'extraction inventoriées sont des nettoyages de
    sur-génération des extracteurs, documentés et gardés par un DOM précis.
-   Leur effet est généralement absent des artefacts persistés : une trace
    passive des déclenchements est nécessaire avant tout retrait.
-   Le seuil `score>=3` de l'heuristique de champ générique est documenté
    (docstring).

## 7. Points restés non vérifiés

-   Deux diagnostics existent sans dossier `failure_cases/` d'origine :
    soit l'outil de diagnostic accepte un dossier `snapshots/` brut, soit
    un dossier a été supprimé à la main. Non tranché.
-   Critère de sélection des 10 cas promus sur 38 : aucun critère trouvé
    dans le code, vraisemblablement une décision de l'opérateur.
-   Les groupes de cas de même cible n'ont pas été comparés au niveau DOM :
    captures quasi simultanées ou occurrences indépendantes, non tranché.
-   Aucune frame capturée sur les 38 cas : « aucune iframe » ou « iframes
    sous le seuil de rétention », non distingué.
-   Absence des artefacts `external_*` sur la majorité des cas : cause non
    vérifiée (aucune ressource, budget, erreur).
-   Vérité terrain de 34 cas sur 38.
-   Fréquence d'appel d'`execute_actions_plan` par parcours, latence réelle
    des appels, fréquence d'atteinte du plafond d'attente de 6 s.
-   Calcul exact de `target_shapes` et `requested_option_dom_facts` dans
    le module de replay (non ouvert).

## 8. Tâches distinctes du BDL

-   Correction des coquilles de `_sanitize_instruction_with_page_context`
    (prompt de correction séparé).
-   Décision sur le sort de `question_block_analyzer.py`.
-   Avant de committer l'index du corpus dans un dépôt public : retirer de
    ce livrable le jeton de session et l'identifiant de répondant cités
    dans sa comparaison des deux cas Qualtrics.
-   Les dossiers `snapshots/` bruts contiennent des URLs avec jetons de
    session : ne pas les copier tels quels dans le dépôt.

## 9. Corpus réel et mesures de taille (indexation BDL-2a)

Mesures sur les 38 cas de `snapshots/` :

``` text
capture d'écran      médiane ~35 Ko   maximum ~136 Ko
DOM HTML             médiane ~33 Ko   maximum ~274 Ko
MHTML (8 cas)        médiane ~405 Ko  maximum ~546 Ko
external_scripts     médiane ~731 Ko  maximum ~952 Ko (12 cas)
external_stylesheets maximum ~162 Ko  (11 cas)
external_requests    maximum ~139 Ko  (9 cas)
frames capturées     0 sur 38
```

Aucun cas n'atteint le plafond théorique de 4 Mio de scripts. Les
scripts externes dominent le poids des snapshots, mais un oracle d'action
n'en a pas besoin : faits runtime et DOM post-action suffisent.

## 10. Règles du document d'architecture du cœur protégé

Le document `Utils/SURVEYBOT_PROTECTED_CORE_ARCHITECTURE.md` existe et
définit la séparation des responsabilités. Règles pertinentes pour le
BDL :

-   le bot de production détecte et enregistre ; diagnostic, patch,
    replay, validation et consolidation relèvent du worker local/dev ;
-   production sans retry ni auto-correction passive ;
-   les validators vérifient les incohérences fortes sans devenir un
    second analyseur DOM (cohérent avec le principe d'indépendance de
    l'oracle) ;
-   quatre niveaux de preuve non interchangeables pour attribuer une
    fonction à un incident : `involved`, `suspected`,
    `root_cause_confirmed`, `patched` ;
-   l'agent qui écrit un patch ne met jamais à jour la baseline
    d'intégrité ; la décision d'adoption précède toute actualisation.

------------------------------------------------------------------------

# 21. Philosophie de développement

Le Bug Detection Layer doit respecter les mêmes principes que le reste
du projet :

-   DOM-first ;
-   comportement prédictible ;
-   peu de branches ;
-   peu de fallbacks ;
-   pas de logique spécifique ajoutée pour un seul site sans
    justification DOM ;
-   budgets bornés pour toute boucle ;
-   aucun contrôle visuel obligatoire dans le flux normal ;
-   observation passive lorsque possible ;
-   aucune modification du comportement du bot simplement pour améliorer
    la détection ;
-   priorité à une couverture stable de 80--90 % plutôt qu'à une
    tentative de couverture universelle ;
-   ne pas confondre complexité supplémentaire et amélioration réelle de
    la fiabilité.

------------------------------------------------------------------------

# 22. Point de vigilance majeur

Le plus grand risque de ce chantier serait de construire un détecteur
tellement complexe qu'il reproduise progressivement toute la logique de
SurveyBot.

La cible n'est pas :

``` text
deuxième SurveyBot
```

mais :

``` text
mécanisme indépendant de détection des incohérences
```

La question à poser pour chaque nouvelle règle est :

> **Cette règle apporte-t-elle une preuve indépendante ou
> augmente-t-elle seulement la complexité ?**

Si elle augmente la complexité sans améliorer clairement la
prédictibilité ou la capacité de détection, elle ne doit pas être
ajoutée.

------------------------------------------------------------------------

# 23. État de départ

À la création de ce document :

``` text
Bug Detection Layer       EN COURS (BDL-0, 1, 3, 4, 5 v1 clos ; BDL-5 v2 en cours ; BDL-6 à 9 non commencés)
Extraction oracle         TERMINÉ (BDL-4 clos le 2026-11-16 : oracle d'observation livré, mesuré sur 26 pages ; 0 déclenchement, angle mort documenté)
Action oracle             TERMINÉ (BDL-3 clos le 2026-11-05 : oracle d'observation livré, 1re collecte faite)
CTA oracle                LIVRÉ MINIMAL, NON MESURÉ (BDL-5 v2 : collecte, oracle `Survey/cta_oracle.py` câblé dans le JSONL, outil `tools/bdl5_measure.py` ; corpus à annoter ; aucun failure case)
CTA slider handling       À intégrer explicitement
Corpus de référence       14 cas indexables, suite de non-régression (BDL-2a) ; corpus de collecte PASS : action (`bdl_collect_action`), extraction, CTA
Mesure FN/FP              À mettre en place (1re collecte BDL-3 : 0 FALSE_POSITIVE / FALSE_NEGATIVE sur 137 actions)
Échantillonnage PASS      À concevoir
IA d'interprétation       NON NÉCESSAIRE À CE STADE
Intégration AutoFix       CONCEPTUELLEMENT DÉFINIE
Contrat de représentation LIVRÉ v0.5 — BDL-1 CLÔTURÉ (2026-10-29)
Retrait règles parasites  CAP LONG TERME (BDL-9)
```

La Phase 1B existante reste utile et constitue le socle expérimental de
ce chantier. Elle ne doit cependant plus être considérée comme limitée
aux seuls bugs d'extraction et d'action.

------------------------------------------------------------------------

# 24. Décision actuelle

La décision de conception issue des discussions est :

> **Avant de chercher à rendre l'AutoFix plus autonome, fiabiliser le
> mécanisme qui décide qu'un bug existe réellement.**

Le Bug Detection Layer doit donc devenir une couche distincte, placée
entre l'exécution de SurveyBot et la création d'un failure case.

Son rôle n'est pas de corriger.

Son rôle n'est pas de réimplémenter les extracteurs.

Son rôle n'est pas de remplacer `cta_handler.py`.

Son rôle est de fournir une observation indépendante et mesurable
permettant de déterminer :

``` text
PASS
SUSPECTED
BUG_CONFIRMED
```

pour :

``` text
EXTRACTION
ACTION
CTA
```

et d'améliorer progressivement sa propre fiabilité à partir des cas
réels rencontrés en production/test.

------------------------------------------------------------------------

# 25. Journal des décisions

## 2026-10-11 --- Révision de la feuille de route

Décisions issues de la discussion de revue :

1.  Le corpus passe avant les oracles (ancienne BDL-5 devenue BDL-2).
2.  Ordre d'implémentation des oracles : ACTION → CTA → EXTRACTION
    (extraction en dernier : plus fort risque de faux positifs lié aux
    règles historiques).
3.  Fusion de l'ancienne BDL-0 (cartographie) et de l'ancienne BDL-1
    (taxonomie).
4.  Ajout de l'inventaire des règles altérant extraction/action dans
    BDL-0.
5.  Ajout du contrat de représentation attendue (BDL-1) pour éviter la
    circularité de l'oracle.
6.  Ajout de BDL-9 : retrait des règles parasites (cap long terme),
    procédure en §20 ter, avec procédure d'exception à la règle « zéro
    modification d'extracteur existant ».
7.  Oracle défini comme fonction pure sur artefacts capturés.
8.  SUSPECTED : journalisé uniquement en v1, sans promotion automatique.
9.  CTA v1 : liste fermée de signaux de changement.
10. Précision de rôle : le BDL ne remplace pas les règles historiques, il
    rend leur retrait évaluable.

Correspondance de numérotation (ancienne → nouvelle) :

``` text
ancienne BDL-0 + BDL-1  → BDL-0
(nouveau)               → BDL-1 (contrat)
ancienne BDL-5 (corpus) → BDL-2
ancienne BDL-3 (action) → BDL-3
ancienne BDL-4 (CTA)    → BDL-4
ancienne BDL-2 (extr.)  → BDL-5
ancienne BDL-6, 7, 8    → BDL-6, 7, 8
(nouveau)               → BDL-9
```

## 2026-10-11 --- Seconde révision après la phase BDL-0

Décisions validées après lecture de l'inventaire et des vérifications :

1.  Ordre des oracles : ACTION → EXTRACTION → CTA (remplace la décision 2
    de la première révision).
2.  CTA en v1 : observabilité uniquement (résultat CTA structuré en
    mémoire), sans oracle ni failure case tant qu'aucun hook n'existe.
3.  Enregistrer la valeur réellement utilisée et un statut par action,
    par ajout purement additif dans la trace existante (touche
    `action_dispatcher.py` : diff minimal, validation explicite).
4.  Mode collecte par flag d'environnement pour récolter des cas `PASS`
    en test ; en production, seuls les faits runtime avant/après sont
    capturés.
5.  Le corpus actuel est une suite de non-régression ; les taux de
    precision et de recall attendent les données du mode collecte.

Correspondance de numérotation par rapport à la première révision :

``` text
BDL-4 (CTA)         → BDL-5 (CTA : observabilité v1)
BDL-5 (extraction)  → BDL-4 (extraction)
BDL-2 (corpus)      → BDL-2 (index + mode collecte)
```

## 2026-10-11 --- Indexation du corpus (BDL-2a) et correction d'une erreur

1.  BDL-2a terminée : 38 cas sur cinq emplacements, `snapshots/` hors
    dépôt est le sur-ensemble ; environ 21 situations indépendantes ;
    vérité terrain connue pour 4 cas seulement (voir §20 quinquies,
    point 9).
2.  Les deux cas Qualtrics du 23 septembre sont deux captures de la même
    session et de la même page, pas deux occurrences indépendantes.
3.  Le document d'architecture du cœur protégé existe sous un autre nom
    (`Utils/SURVEYBOT_PROTECTED_CORE_ARCHITECTURE.md`). La référence à un
    fichier nommé autrement venait d'un prompt de travail, pas du
    template de prompt du projet : la mention antérieure d'une correction
    de template était erronée et a été retirée du §20 quinquies.
4.  Le retrait de règles (BDL-9) est soumis à la règle de la baseline
    d'intégrité : adoption humaine avant toute mise à jour.

## 2026-10-28 --- BDL-2b : mode collecte des plans d'actions PASS

1.  Mode collecte implémenté pour la famille ACTION (hook d'action de
    `page_snapshot.py`, enregistrement dans `failure_recorder.py`). Voir
    §20, BDL-2, volet 2b, pour le détail du fonctionnement.
2.  Décisions de conception : flag distinct de `SURVEY_OBSERVABILITY` ;
    racine de collecte distincte de `snapshots/` ; rapport collecté nommé
    `pass_report.json` (et non `validation_report.json`), pour qu'un
    dossier collecté présenté par erreur au `failure_case_builder` soit
    vu comme un case incomplet et non comme un échec réel ; pas de DOM ni
    de screenshot sur un `PASS` (coût, §20 quinquies point 5) ; plafond
    par racine incluant les dossiers déjà présents.
3.  Vérifications : 14 tests synthétiques ajoutés
    (`tests/test_bdl_collect_action.py`) ; ils échouent sans le patch.
    Suite complète : 225 tests avant, 239 après ; 14 échecs identiques
    avant et après, présents sur la branche sans le patch (vérifié sur une
    copie propre). Parmi eux, 2 (`test_static_validator_activation`)
    s'expliquent par l'absence de `pytest` dans l'environnement de test
    et disparaissent une fois installé ; 12
    (`test_action_validator_qt_native_checked_exclusion`) subsistent, de
    cause non déterminée et sans lien établi avec 2b (même résultat sous
    Python 3.11, version du Dockerfile). Registre d'intégrité : 58/58.
4.  Restant à faire : mesurer le surcoût d'un run local avec le flag
    actif ; définir une règle d'échantillonnage et d'annotation des `PASS`
    collectés avant que le volume n'augmente (sans vérité terrain, le
    corpus collecté ne permet aucune mesure de précision ou de recall,
    voir BDL-6/BDL-7) ; instruire séparément les 12 échecs préexistants.
5.  Hors périmètre, non modifié : la section 23 (état de départ à la
    création du document) conserve son contenu d'origine.

## 2026-11-04 --- BDL-3 : observabilité par action et oracle d'observation

1.  PR #428 (résultat par action, valeur demandée / préparée) fusionnée
    dans la branche de travail. Défaut trouvé à la validation : seul le
    chemin d'échec de `page_snapshot.py` transmettait `action_results` à
    `build_action_trace` ; les traces `*_action_pass` (collecte BDL-2b)
    retombaient sur le plan brut. Corrigé (`_collect_action_pass`) avec un
    test de régression (`tests/test_bdl3_pass_path.py`). Validé en run
    local sur une trace réelle (radio) avec `tools/check_bdl3_trace.py`.
2.  Limite connue : `dispatcher_value` est la valeur juste avant
    `execute_action`, pas la valeur finale après transformation interne
    d'une stratégie. Sur le cas réel observé, `value` et `requested_value`
    sont identiques : un cas avec transformation reste à observer.
3.  Décisions : (a) IFOP zip2city écarté comme prérequis ; (b) le défaut de
    `SURVEY_BDL_COLLECT` reste `"1"` (usage prévu : mode attach / runs de
    test ; sans `SURVEY_OBSERVABILITY` actif le hook n'est pas installé, et
    celui-ci est désactivé par défaut en prod) — le test
    `test_flag_off_writes_nothing_and_adds_no_capture` et la docstring sont
    alignés sur le code, un test couvre le défaut ; (c) l'oracle reste en
    observation seule : aucune cascade de détection, aucun signal existant
    réécrit.
4.  Oracle (`Survey/action_oracle.py`, branché dans `build_action_trace`) :
    verdict par action comparant le succès annoncé à l'état « après ».
    Validé par 13 tests synthétiques et appliqué à des traces réelles
    (`CONFIRMED` uniquement à ce jour). Aucun `FALSE_POSITIVE` / `FALSE_NEGATIVE` réel n'a encore
    été observé : la précision de l'oracle n'est pas mesurée.
5.  Vérifications : sur Windows (Python 3.11.9), avant alignement du flag,
    241 tests passés et 1 échec (celui du flag) ; les 12 tests
    `test_action_validator_qt_native_checked_exclusion` y passent, alors
    qu'ils échouent dans l'environnement Linux / Python 3.12 utilisé pour
    préparer le patch (cause non instruite, apparemment liée à
    l'environnement).
6.  Restant à décider : promouvoir ou non `FALSE_POSITIVE` sur un plan
    `PASS` en incident enregistré (cela alimenterait `failure_cases` et donc
    AutoFix : décision explicite requise) ; couvrir dropdown et matrix ;
    obtenir la valeur réellement appliquée si une stratégie la transforme.
7.  Critère de clôture défini (voir BDL-3) : au moins 20 plans `PASS` réels
    sur au moins 3 familles, revue manuelle des verdicts autres que
    `CONFIRMED`, relevé du taux d'`INCONCLUSIVE`, tests synthétiques
    tenant lieu de preuve si aucun vrai échec n'apparaît. Seuils
    d'acceptation non fixés. L'oracle v1 n'exploite que l'état « après »,
    pas la transition avant / après (voir §9).
8.  Pages « slide » : voir BDL-3 (cas connu). Décision différée : traiter ou
    non ces faux échecs avant qu'ils n'alimentent AutoFix. La preuve de
    `FALSE_NEGATIVE` reste insuffisante (une page peut aussi disparaître pour
    une autre raison) : l'oracle ne fait que relever le motif.
9.  Première collecte (voir BDL-3, « Résultats de la première collecte ») :
    47 plans `PASS` avec verdict, 117 `CONFIRMED` / 20 `INCONCLUSIVE` sur 137
    actions, aucun `FALSE_POSITIVE` ni `FALSE_NEGATIVE`. Critère de clôture
    rempli aux seuils près, qui restent à fixer. Limite de capture notée sur
    les carrousels (faits identiques d'un groupe à l'autre) ; position
    retenue : ne pas étendre l'oracle au signal de classe CSS, traiter la
    capture séparément. À décider : seuils d'acceptation et clôture de
    BDL-3 ; traitement des faux échecs des pages « slide » (point 8).

## 2026-11-05 --- Clôture de BDL-3 et ouverture de BDL-4

1.  BDL-3 est déclaré terminé par l'utilisateur. Base : les quatre
    conditions du critère de clôture sont remplies sur la première
    collecte (47 plans `PASS`, 137 actions, 117 `CONFIRMED`, 20
    `INCONCLUSIVE` soit 15 %, aucun `FALSE_POSITIVE` ni `FALSE_NEGATIVE`).
    Clôture sans seuil numérique : les seuils d'acceptation n'ont jamais été
    fixés.
2.  Livrés : résultat par action et valeurs demandée / préparée dans
    `action_trace.json` (chemins échec et `PASS`), oracle d'observation
    (`Survey/action_oracle.py`, motif `target_gone_after_action` pour les
    pages « slide »), outil de contrôle `tools/check_bdl3_trace.py`,
    défaut de `SURVEY_BDL_COLLECT` aligné sur le code, isolation du
    diagnostic manuel hors de pytest.
3.  Les points ouverts hors BDL-3 sont listés dans la section BDL-3
    (« Reste ouvert après la clôture de BDL-3 ») ; aucun n'est tranché.
4.  BDL-4 (oracle d'extraction) est ouvert. Démarrage par un audit en
    lecture seule (cadrage dans la section BDL-4), puis patch minimal avec
    validation explicite.

## 2026-11-15 — Validation de la collecte BDL-4

1. L'étape 1 (trace passive des déclenchements de règles) est implémentée
   et validée.
2. L'étape 2 (collecte des extractions réussies) est implémentée.
3. Un run en mode attach a confirmé la création d'un artefact dans
   `bdl_collect_extraction`, contenant une extraction radio et un événement
   de règle `aux_text_choice_group` avec l'effet `removed`.
4. `SURVEY_BDL_EXTRACT_SAMPLE=1` permet de collecter chaque page éligible.
5. Une trace explicite a été ajoutée pour les pages écartées par
   l'échantillonnage, sans log d'exclusion pour les pages collectées.
6. L'étape 3 (oracle d'extraction minimal) reste à implémenter.

## 2026-11-16 — Clôture de BDL-4 et ouverture de BDL-5

1. BDL-4 est déclaré terminé par l'utilisateur. Base : critères de clôture
   C1 à C6 de l'étape 4 remplis (26 pages annotées, 47 blocs, 43 `PASS`,
   4 `INCONCLUSIVE`, aucun `SUSPECTED` ni `BUG_CONFIRMED` ; 1 bloc faux annoté
   non détecté). Clôture sans seuil de précision ni de rappel.
2. Livrés : trace passive des règles, collecte des extractions réussies
   (avec `options_count`), oracle d'observation
   (`Survey/extraction_oracle.py`), outil de mesure `tools/bdl4_measure.py`,
   fixtures réelles `tests/test_extraction_oracle_real_fixtures.py`.
3. Constat : un oracle structurel seul ne détecte pas les erreurs de contenu
   observées (texte de question erroné, blocs manquants).
4. Les points ouverts hors BDL-4 sont listés dans la section BDL-4
   (« Reste ouvert après la clôture de BDL-4 ») ; aucun n'est tranché.
5. BDL-5 (CTA : observabilité v1) est ouvert. Démarrage par un audit en
   lecture seule, puis patch minimal avec validation explicite. Point à
   neutraliser en premier : `_did_progress` (faux positif construit quand les
   marqueurs avant et après sont vides).

## 2026-11-17 — Clôture de BDL-5 et ouverture de BDL-6

1. BDL-5 (CTA : observabilité v1) est déclaré terminé par l'utilisateur.
   Base : périmètre v1 réduit livré (trace passive, couverture déclarée,
   tests de non-régression), cinq décisions d'architecture validées
   (section BDL-5). Clôture sans mesure en run réel et sans seuil : elle est
   listée dans « Reste ouvert après la clôture de BDL-5 ».
2. Livrés : `Survey/cta_trace.py`, deux installateurs dans
   `Survey/page_snapshot.py`, flag `SURVEY_BDL_CTA_TRACE`, trois fichiers de
   tests. `cta_handler.py` n'est pas modifié.
3. Constat : l'enveloppe d'un point de passage unique (`_click_with_intercept`)
   permet d'observer les CTA sans toucher au cœur protégé, mais elle ne voit
   ni les cinq clics qui le contournent ni les chemins CTA propres à
   `survey_executor.py` et `action_dispatcher.py` ; la couverture est donc
   déclarée (compteurs) et non supposée.
4. Constat : `_did_progress` conserve trois voies vers `True` sans preuve ;
   leur comportement est désormais figé par des tests « PIN », pas corrigé.
5. Les points ouverts hors BDL-5 sont listés dans la section BDL-5
   (« Reste ouvert après la clôture de BDL-5 ») ; aucun n'est tranché.
6. BDL-6 (mesure de qualité) est ouvert. Démarrage par un cadrage en lecture
   seule : l'oracle CTA n'existant pas, la mesure ne peut porter que sur les
   familles ACTION et EXTRACTION tant qu'aucun verdict CTA n'est produit.

## 2026-11-17 — Ordonnancement : oracle CTA avant BDL-6

1. Décision de l'utilisateur : l'oracle CTA (BDL-5 v2) précède BDL-6, qui
   mesurera ensuite les trois familles (ACTION, EXTRACTION, CTA). Cette
   décision remplace le point 6 de l'entrée précédente : BDL-6 n'est pas
   ouvert, il attend la collecte CTA.
2. BDL-5 v1 reste clos (observabilité) ; l'oracle est inscrit comme suite
   explicite (section BDL-5 v2), avec son propre découpage : collecte, oracle
   d'observation minimal, annotation et mesure.
3. Les règles de départ de l'oracle sont une proposition, pas une décision :
   elles sont à valider lors de l'audit en lecture seule de la v2.
4. Premier cas réel de la trace observé : `PASS` en mode normal, quatre
   signaux changés. Aucun cas d'abstention ou de `SUSPECTED` encore observé.
5. Prochaine étape : audit en lecture seule de la v2 (unité de collecte,
   point de vidage des buffers, cas d'interception non capturée), puis patch
   minimal avec validation explicite.

## 2026-11-18 — Audit BDL-5 v2 et décisions

1. Audit en lecture seule de la v2 réalisé (constats dans la section
   BDL-5 v2). Constat principal : l'unité « page » vidée au snapshot est
   décalée d'un cran par rapport au clic CTA de fin de page et ne vide jamais
   le dernier clic ; l'unité retenue est l'événement.
2. Décisions validées par l'utilisateur (six, listées dans la section
   BDL-5 v2) : mode `CTA_INTERCEPT_ONLY` ignoré par l'oracle et non persisté ;
   persistance à la création de l'événement ; `unobserved_path` persistés pour
   la couverture seulement ; règles de départ comme hypothèse à geler sur
   corpus ; URLs assainies, plafond en octets, flag `SURVEY_BDL_CTA_COLLECT` ;
   règle `CTA_INTERCEPT_ONLY` retirée du template des prompts Claude Code.
3. La règle de §20 quater « `CTA_INTERCEPT_ONLY` actif → absence de navigation
   = `PASS` » est annotée obsolète (mode « confirmé = 0 en prod »).
4. Le durcissement du `PASS` (signaux forts seulement) évite un faux négatif
   construit par conception : `txt` et `notifSig` changent aussi après un
   clic raté qui affiche une erreur.
5. Prochaine étape : patch de collecte (étape 1 de la v2), puis quelques
   jours de collecte réelle avant d'écrire l'oracle.

## 2026-11-22 — Oracle CTA minimal livré (étape 2 de BDL-5 v2)

1. Oracle écrit avant la collecte réelle de plusieurs jours que prévoyait le
   plan du 2026-11-18 (point 5 ci-dessus) : décision prise dans cette session,
   pas une révision du découpage. Module `Survey/cta_oracle.py` (fonction pure
   `evaluate_cta_click`), tests synthétiques `tests/test_bdl5_cta_oracle.py`
   (24 tests), sur des fixtures au format exact persisté par
   `record_collected_cta` — aucun corpus réel disponible à ce jour. Zéro diff
   sur le cœur protégé et sur la collecte existante (deux fichiers nouveaux
   seulement).
2. Les sept règles de départ (tableau de la section BDL-5 v2) sont
   implémentées telles quelles, dans cet ordre ; `BUG_CONFIRMED` n'est jamais
   produit. Une raison dédiée ferme la liste (`malformed_record`) pour un
   enregistrement `kind="click"` dont `signals_changed` est absent ou mal
   typé ; une entrée qui n'est pas un dict donne `None`.
3. Écart d'interprétation non tranché par la section BDL-5 v2, à confirmer :
   le signal `url` (règle 4) est vérifié sur `page_before.url`/`page_after.url`
   (lecture indépendante du marqueur, toujours tentée par la collecte) plutôt
   que sur les URL de marqueur ; un `url` listé mais identique retombe dans
   les règles 6/7 (`SUSPECTED`/`INCONCLUSIVE` selon le marqueur) plutôt qu'une
   raison dédiée « url ignoré ».
4. Suite complète (417 tests) verte, aucune régression, aucun échec
   préexistant. Contrôle de mutation manuel (quatre mutations ciblées :
   inversion de la règle 2, inversion des règles 6/7, contournement de la
   vérification `url` de la règle 4, ajout de `txt` aux signaux forts) :
   les quatre détectées par la suite, module restauré à l'identique.
5. Conséquence : les règles restent une hypothèse à geler sur corpus réel,
   non modifiée par ce patch. Prochaine étape inchangée : quelques jours de
   collecte réelle, puis cadrage et outillage de l'étape 3 (annotation et
   mesure, partagé avec BDL-6).

## 2026-12-12 --- Mise à jour de la documentation (écarts doc/code)

Audit en lecture seule de la branche `BDL` (dernier code : 1f95da4), puis
correction de ce suivi uniquement ; aucun code modifié.

1. En-tête et §23 : « non implémenté » / « CONCEPTION » / « CTA oracle non
   commencé » remplacés par l'état réel (voir ci-dessus).
2. BDL-2b : « validation par un run local à faire » retiré. Le run local est
   fait (collecte réelle : 51 dossiers action au 2026-11-04, extraction
   2026-11-15, CTA 2026-11-17). Reste non mesuré : le surcoût d'un run
   (RHS-140).
3. Racine de collecte action : `./bdl_collect_action` dans le code
   (`failure_recorder._bdl_collect_root`) ; le doc disait `./bdl_collect`.
   `tools/check_bdl3_trace.py` garde `bdl_collect` comme défaut : écart de
   code, non corrigé ici (docs uniquement).
4. BDL-5 v2 : l'oracle CTA est câblé dans la collecte (commit 1f95da4, champ
   `oracle`) ; `qcRadioSig` est aligné entre `cta_handler`, `cta_trace.SIGNALS`
   et l'oracle (signal faible). Cela clôt la dérive relevée par l'audit du
   2026-12-10.
5. BDL-5 v2 étape 3 : `tools/bdl5_measure.py` et `tests/test_bdl5_measure.py`
   existent (commit 57092f3). Le fichier d'annotations `bdl5_cta_annotations.csv`
   n'a que son en-tête : aucune mesure n'a encore été produite.
6. Inchangé et vrai : aucun verdict d'oracle n'alimente failure_cases ni
   AutoFix ; BDL-6 à 9 non commencés. Tests `-k bdl` : 194 verts.
