---
name: update
description: Met à jour les plugins Palan eux-mêmes (dev, feature-checklist, notch-status) de bout en bout et sans intervention, de la modification à l'installation vérifiée. À utiliser dès qu'il s'agit de mettre à jour, corriger, améliorer ou publier le skill feature, le plugin dev, ses agents ou ses hooks, ou de savoir quelle version est installée. Pas pour une fonctionnalité d'un autre dépôt, qui relève du skill feature.
---

Demande : $ARGUMENTS

Tu mènes la mise à jour seul, jusqu'à la version installée et vérifiée. Tu ne
t'arrêtes que dans les cas listés en fin de document.

L'outil : `python3 ${CLAUDE_PLUGIN_ROOT}/skills/update/scripts/plugins.py`, noté
`plugins.py` ci-dessous. Un code de retour 0 veut dire que tout va bien ; sinon
chaque ligne dit ce qui bloque.

## 1. Situer

Lance `plugins.py status`.

Si la demande est seulement d'avoir la dernière version, sans changement de
contenu : lance `plugins.py sync`, donne la version obtenue, et c'est terminé.

## 2. Modifier, jamais dans le dossier source

La source unique est `main` du dépôt `enzomerand/palan-plugins`. Son clone local
est le chemin `installLocation` de `palan` dans
`~/.claude/plugins/known_marketplaces.json`. Claude Code lit les plugins en
direct dans ce dossier : une branche ou un brouillon y deviendrait aussitôt la
version active de toutes les sessions. Il reste donc sur `main`, propre, et seul
`sync` y touche. N'édite jamais non plus `~/.claude/plugins/cache`.

Travaille dans un worktree temporaire, un par mise à jour :
`git -C <clone> fetch origin main`, puis
`git -C <clone> worktree add <dossier temporaire>/palan -b <slug> origin/main`.
Reste dans le dossier de la session : `git -C <worktree>` pour chaque commande
git, et `-R enzomerand/palan-plugins` pour chaque commande `gh`, avec
`--head <slug>` à la création de la pull request. Sans cela, `gh` viserait le
dépôt de la session.

Si `palan` n'est pas une source `directory`, il n'y a pas de clone : fais-en un
dans un dossier temporaire et travaille sur une branche de ce clone.

Vérifie `gh auth status` avant de modifier quoi que ce soit : sans `gh`, la fusion
devrait passer par le clone en direct, donc arrête-toi et dis-le.

Suis ensuite le skill `feature` de ce plugin, avec ces sept différences :

- La suite de tests et les portes gratuites sont `plugins.py check --root <worktree>`.
- Avant la revue, lance `plugins.py bump <plugin> <niveau> --root <worktree>`
  pour chaque plugin modifié, une seule fois par pull request, sauf si `check`
  signale que `main` a atteint la même version entre-temps. `patch` : correction
  ou reformulation. `minor` : comportement ajouté ou changé. `major` : une
  commande, un skill ou un agent est retiré ou renommé.
- Relis tout texte de skill modifié comme une consigne : une règle ajoutée ne
  doit en contredire aucune autre, et une règle remplacée disparaît.
- La commande de fusion est, en entier :
  `gh pr merge <slug> -R enzomerand/palan-plugins --squash --delete-branch --match-head-commit "$(git -C <worktree> rev-parse --verify <slug>)"`.
  Sans `-C`, le SHA serait vide et ne protégerait plus rien.
- Si `gh pr merge --delete-branch` échoue parce que `main` est ouvert dans le
  clone, vérifie avec `gh pr view` que la fusion a eu lieu avant de réessayer.
- Le journal `.claude/work/journal.csv` se tient dans le clone, où Git l'ignore :
  dans le worktree, il disparaîtrait avec lui.
- Le compte rendu attend la fin de l'étape 3 ci-dessous : avant, il compterait la
  branche de la mise à jour. Ses commandes de comptage se lancent avec
  `git -C <clone>`, sinon elles compteraient les branches du dépôt de la session.

## 3. Installer et vérifier

Après la fusion, lance `plugins.py sync`. Il avance le clone, met à jour les
plugins installés et compare les versions. Tant qu'il ne rend pas 0, la mise à
jour n'est pas terminée. Un plugin nouveau dans la marketplace n'est pas installé
par `sync` : `claude plugin install <plugin>@palan` si la demande le prévoit.

Retire ensuite le worktree, puis la branche locale et la branche distante si elles
existent encore, aux conditions de l'étape 7 du skill `feature`, avec
`git -C <clone>`. Écris alors le compte rendu, suivi d'une seule ligne : une session
déjà ouverte prend la nouvelle version après `/reload-plugins`, sauf si elle a déjà
lancé le skill modifié, dont l'ancien texte reste dans la conversation : il faut alors
en ouvrir une nouvelle. Si la fusion a eu lieu mais
que `sync` échoue toujours, écris-le quand même, avec cet échec sous « À toi ».

## Retour arrière

Si la nouvelle version se comporte mal, dans un nouveau worktree :
`git revert --no-commit <commit squash de la fusion>`, puis
`git checkout origin/main -- plugins/<plugin>/.claude-plugin/plugin.json` pour
garder le numéro publié, puis `bump patch` et la suite normale. La version doit
monter, sinon elle ne s'installe pas. Si le revert touchait autre chose dans ce
fichier, refais ce changement à la main.

## Quand t'arrêter

- `sync` refuse d'avancer parce que le clone contient du travail non poussé :
  montre-le, ne l'écrase pas, ne le remise pas.
- Le changement affaiblit `git-guard.sh` ou une permission : il faut un accord
  explicite.
- La revue garde un bloquant après deux cycles.
- `status` signale un doublon : ne le supprime pas de toi-même. S'il est actif
  ou vient du compte claude.ai, dis-le en une ligne, car il peut être lancé à la
  place du bon.
