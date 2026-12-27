# Marketplace palan

## Commandes
- État des versions : `python3 plugins/dev/skills/update/scripts/plugins.py status`
- Toutes les portes : `python3 plugins/dev/skills/update/scripts/plugins.py check --root .`
- Tests Python seuls : `python3 -B -m unittest discover -s plugins/dev/tests`
- Tests d'un mod : `claude plugin test plugins/<nom>`

## Architecture
- `.claude-plugin/marketplace.json` : liste des plugins, sans numéro de version.
- `plugins/<nom>/.claude-plugin/plugin.json` : seul endroit où vit la version.
- `feature-checklist` dépend de `dev` ; le skill `feature` appelle son outil `report` s'il existe.

## Conventions
- Toute modification passe par le skill `dev:update`.
- Un plugin modifié change de version dans la même pull request.
- Aucune intégration continue : les portes tournent en local.

## Pièges
- Claude Code lit ce dossier en direct quand il est enregistré en source `directory` : ne pas y changer de branche, travailler dans un worktree.
- `git-guard.sh` lit le texte de la commande : un fichier écrit par heredoc qui contient une commande interdite est refusé. Utiliser l'outil d'édition.
