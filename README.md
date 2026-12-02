# Recherche de scènes dans VLC

Extension VLC pour rechercher une scène à partir d'une description visuelle.
L'indexation et la recherche s'exécutent localement avec le modèle
[Mistral Multimodal Embed (Clipstral)](https://huggingface.co/mistralai/mistral-multimodal-embed-1B).
La vidéo d'origine n'est pas modifiée.

## Prérequis

- Windows, VLC 3.x et Python 3.12 64 bits.
- GPU NVIDIA compatible CUDA et bfloat16, avec un pilote récent. L'indexation à
  448 px demande davantage de mémoire vidéo que l'ancienne version à 224 px ;
  8 Go peuvent ne pas suffire selon la vidéo et le GPU.
- FFmpeg et FFprobe disponibles dans le `PATH`.
- Accès à Hugging Face au premier lancement et espace libre pour les poids
  (environ 2,5 Go), PyTorch et les index.

Cette configuration a été testée avec Python 3.12, PyTorch 2.6.0 CUDA 12.4 et
Transformers 5.24.1. D'autres versions ou GPU ne sont pas garantis. La version
CUDA affichée par `nvidia-smi` indique la compatibilité maximale du pilote :
elle ne nécessite pas d'installer un toolkit CUDA correspondant.

Pour installer FFmpeg sur Windows, vérifiez d'abord la politique informatique
applicable. Par exemple, avec Windows Package Manager :

```powershell
winget install --id Gyan.FFmpeg --exact
```

Rouvrez PowerShell, puis vérifiez `ffmpeg -version` et `ffprobe -version`. Si
ces commandes ne sont pas trouvées, ajoutez le dossier contenant `ffmpeg.exe`
et `ffprobe.exe` au `PATH` utilisateur. L'installateur vérifie les deux outils.

## Installation

Depuis PowerShell, dans le dossier du projet :

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install torch==2.6.0+cu124 torchvision==0.21.0+cu124 --index-url https://download.pytorch.org/whl/cu124
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\install.ps1
```

PyTorch et torchvision sont installés séparément depuis l'index CUDA de
PyTorch ; `requirements.txt` contient les autres dépendances. Les deux commandes
pip sont nécessaires. Ce choix de versions exige un pilote compatible CUDA 12.4.

Le script d'installation copie l'extension dans le dossier VLC de l'utilisateur
et enregistre le chemin du projet dans `%LOCALAPPDATA%\VLC-Clipstral`.
Relancez `install.ps1` si vous déplacez le dossier du projet ou mettez l'extension
à jour. Si une installation différente existe déjà, utilisez
` .\install.ps1 -Force` uniquement après avoir vérifié que vous souhaitez la
remplacer. Redémarrez VLC après l'installation.

## Utilisation

1. Ouvrez un fichier vidéo local dans VLC.
2. Dans **Vue**, choisissez **Rechercher une scène**.
3. Attendez la fin de l'indexation dans la fenêtre de progression séparée.
4. Dans la fenêtre VLC, décrivez la scène et cliquez sur **Rechercher**.

VLC se positionne au début du segment le plus proche. Pour une nouvelle vidéo,
ouvrez-la et cliquez sur **Indexer la vidéo**. Fermer la fenêtre de progression
n'annule pas l'indexation. Une seule vidéo peut être indexée à la fois.

Les segments durent au maximum 16 secondes, avec un pas de 8 secondes. Jusqu'à
16 images sont prélevées sur des intervalles réguliers, sans ajouter de copies
pour les segments courts ou les vidéos à faible cadence. Le processeur du modèle
redimensionne les images en conservant leur ratio, avec un grand côté de 448 px.
Le chevauchement et la résolution supérieure augmentent le temps d'indexation et
la consommation de mémoire. Une action très brève peut échapper à
l'échantillonnage ; le positionnement et les résultats sont approximatifs.
Le score est une similarité cosinus, pas une probabilité ni une garantie de
correspondance. Le son et les dialogues ne sont pas analysés.

## Données et fonctionnement

Les index sont enregistrés dans `%LOCALAPPDATA%\VLC-Clipstral\indexes` et
réutilisés tant que le chemin, la taille et la date de modification du fichier,
ainsi que la version du modèle, restent identiques. Une modification du fichier
ou du traitement peut donc nécessiter une nouvelle indexation. Les anciens
index restent sur le disque mais ne sont pas réutilisés après cette mise à jour.
Supprimez les index de ce dossier
si vous souhaitez libérer de l'espace. Un index illisible n'est pas supprimé
automatiquement : le message d'erreur indique le fichier à supprimer
manuellement pour le recréer.

Un serveur local écoute sur `127.0.0.1:8765` avec un jeton stocké dans le profil
utilisateur. Il s'arrête après 15 minutes d'inactivité, hors indexation. Le
modèle est téléchargé depuis Hugging Face lors de la première utilisation.
Après l'arrêt du serveur, un index existant peut nécessiter le rechargement du
modèle avant la prochaine recherche.
Les vidéos et descriptions ne lui sont pas envoyées. Les journaux d'erreur dans
`%LOCALAPPDATA%\VLC-Clipstral`, ainsi que les erreurs visibles dans VLC ou
transmises par le serveur local, peuvent contenir des chemins de fichiers locaux.
Vérifiez-les avant de les partager.

Le port 8765 doit être libre ou occupé par ce serveur Clipstral. Si un autre
programme l'utilise, arrêtez-le ou libérez ce port avant de réessayer. Les
requêtes de l'extension VLC n'ont pas de délai réseau explicite : si le serveur
se bloque sans répondre, VLC peut attendre. L'ouverture de l'extension lance
automatiquement l'indexation de la vidéo en cours.

Le jeton et les contrôles des requêtes navigateur réduisent l'exposition locale,
mais ne protègent pas contre tous les autres programmes ou utilisateurs locaux.
La protection du jeton dépend aussi des droits du dossier utilisateur.

Le modèle utilise du code distant Hugging Face avec `trust_remote_code=True`.
Le modèle et son code sont figés à la révision
`38fe0971eb3944a1273f429338a9cf704f223bff` ; vérifiez cette source avant de
l'exécuter. Ne rendez pas le serveur local accessible sur le réseau.

## Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Les tests de décodage nécessitent FFmpeg et FFprobe. Les tests automatisés
n'exercent pas l'interface VLC ni l'inférence GPU complète.

## Licence

Le code de ce projet est distribué sous [licence MIT](LICENSE). Les composants
tiers conservent leurs licences :

- PyTorch et torchvision : BSD 3-Clause.
- Transformers et OpenCV : Apache 2.0.
- NumPy : BSD 3-Clause et licences supplémentaires pour les composants inclus.
- Pillow : MIT-CMU.
- VLC : GPL. FFmpeg : LGPL ou GPL selon la compilation et les bibliothèques incluses.
- [Modèle Mistral](https://huggingface.co/mistralai/mistral-multimodal-embed-1B) :
  consultez les conditions et la licence figurant sur sa fiche.

Consultez les notices des versions installées et de leurs dépendances, notamment
les composants CUDA, avant toute redistribution.
