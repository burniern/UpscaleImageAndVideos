# Publieur Instagram & Facebook

Application **locale** (elle tourne sur votre PC Windows) pour :

1. déposer des images et des vidéos ;
2. **améliorer automatiquement leur qualité** (agrandissement par IA, retouches, stabilisation, format exact Instagram/Facebook) ;
3. **comparer avant / après** et valider ;
4. écrire la légende (obligatoire) et ajouter les hashtags en un clic ;
5. **publier** sur Instagram, Facebook ou les deux, tout de suite ou à une date programmée.

Formats : publication simple, **carrousel** (2 à 10 fichiers), **Reel**, **Story**. L'onglet **Historique** liste toutes les publications avec leur statut et les liens.

---

## Installer l'outil (pour tout le monde, en 1 commande)

Aucun compte GitHub n'est nécessaire, et rien à installer avant.

1. Appuyez sur les touches **Windows + R**.
2. Collez cette ligne, puis appuyez sur **Entrée** :

```bash
powershell -ExecutionPolicy Bypass -NoProfile -Command "irm https://raw.githubusercontent.com/burniern/UpscaleImageAndVideos/main/install.ps1 | iex"
```

3. Patientez quelques minutes. Un raccourci **« Publieur Instagram Facebook »** apparaît sur le Bureau, et l'outil s'ouvre.
4. Tapez le **mot de passe de l'événement** donné par l'organisateur. C'est fini : Instagram et Facebook sont connectés.

L'outil se met à jour tout seul à chaque lancement. En cas de problème, relancez simplement la même commande : elle répare l'installation sans perdre les données.

---

## Utilisation au quotidien

Double-cliquez sur le raccourci **« Publieur Instagram Facebook »** du Bureau (ou sur `start.bat` pour l'administrateur). Le navigateur s'ouvre sur l'application. Gardez la fenêtre noire ouverte : la fermer arrête l'application.

1. **Nouvelle publication** : glissez vos fichiers, choisissez le format et les destinations, puis cliquez sur **« Améliorer et voir l'aperçu »**.
2. Patientez pendant le traitement : une barre de progression s'affiche pour chaque fichier.
3. Faites glisser le curseur sur l'image pour comparer **avant / après**.
4. Écrivez la **légende** (obligatoire). Les hashtags par défaut sont déjà ajoutés, et vos groupes de hashtags s'ajoutent en un clic.
5. Cliquez sur **Publier**, ou choisissez **Programmer le…**. Pour une publication programmée, le PC doit être allumé et l'application ouverte à l'heure prévue.

---

## Installation administrateur (organisateur, avec Git)

> Seul l'organisateur a besoin de cette méthode : elle permet de **partager** les comptes et les hashtags avec tout le monde.

### Prérequis (une seule fois par PC)

- **Python 3.10 ou plus récent** : https://www.python.org/downloads/. Pendant l'installation, cochez **« Add python.exe to PATH »**.
- **Git** : https://git-scm.com/download/win (options par défaut).

### Récupérer l'application

Ouvrez « Invite de commandes » dans le dossier où vous voulez l'installer :

```bash
git clone https://github.com/burniern/UpscaleImageAndVideos.git
```

Puis ouvrez le dossier `UpscaleImageAndVideos\social-publisher` et double-cliquez sur **`start.bat`**.

Au premier lancement, l'application installe tout ce dont elle a besoin : environnement Python, FFmpeg pour la vidéo et Real-ESRGAN pour l'IA. Comptez quelques minutes selon la connexion.

### Sur un PC où les comptes sont déjà partagés

Un **bandeau** en haut de la page demande le **mot de passe de l'événement**. Saisissez-le une fois : Instagram, Facebook, les hashtags et les réglages sont retrouvés, et le mot de passe n'est plus demandé sur ce PC.

---

## Connexion à Instagram et Facebook (une seule fois)

> À faire **une seule fois, par l'organisateur**, sur son PC administrateur. Les autres personnes récupèrent la connexion avec le mot de passe de l'événement : elles n'ont **rien à configurer**.

L'outil publie via **[Upload-Post](https://www.upload-post.com)**, un service qui possède déjà sa propre application validée par Meta. Pas besoin de créer d'application chez Meta : on connecte une fois les comptes chez Upload-Post, et l'outil publie avec une **clé d'API**.

### Conditions

- Le compte **Instagram** doit être **professionnel** (Business ou Créateur). Dans Instagram : *Paramètres → Type de compte et outils → Passer à un compte professionnel*.
- Sur Facebook, la publication se fait sur une **Page**, pas sur un profil personnel. Le compte Facebook utilisé pour la connexion doit être administrateur de la Page.

### Étapes (environ 5 minutes)

1. Créez un compte sur https://www.upload-post.com.
2. Ouvrez **API Keys** (https://app.upload-post.com/api-keys) et copiez votre clé.
3. Dans l'outil, onglet **Paramètres**, ouvrez **« Configuration administrateur »** :
   1. collez la clé, puis cliquez sur **Enregistrer la clé** ;
   2. **créez un profil** (par exemple le nom de l'événement) ou choisissez-en un existant ;
   3. cliquez sur **Connecter / reconnecter Instagram et Facebook** : une page Upload-Post s'ouvre, connectez-y Instagram et Facebook ;
   4. revenez dans l'outil et cliquez sur **J'ai connecté mes comptes : actualiser** ; si vous gérez plusieurs Pages, choisissez la bonne.
4. **Partage des comptes** : cliquez sur **Générer** pour créer le mot de passe de l'événement, notez-le, puis cliquez sur **Activer le partage des comptes**. Transmettez ce mot de passe aux personnes qui utiliseront l'outil, par message privé ou de vive voix, jamais publiquement.
5. Cliquez sur **Tester la connexion** pour vérifier.

### Tarifs Upload-Post (à vérifier sur leur site)

- **Gratuit** : 10 publications par mois. Une publication envoyée sur Instagram **et** Facebook compte probablement pour 2, et chaque story compte à part.
- Pour un événement, prévoyez une **formule payante** pour le mois concerné (résiliable ensuite).

---

## Partage des comptes : comment ça marche

- La clé Upload-Post et le profil choisi sont enregistrés **chiffrés** dans `config/comptes.enc`, protégés par le mot de passe de l'événement : 12 caractères minimum, chiffrement scrypt + AES. Sans ce mot de passe, le fichier est inutilisable.
- Les hashtags et réglages non sensibles sont dans `config/reglages.json`.
- **L'organisateur** (installation Git) envoie automatiquement ces fichiers sur GitHub à chaque modification. **Tout le monde** les récupère automatiquement à chaque lancement.
- Les modifications de hashtags faites par les autres personnes restent sur leur PC. Seules celles de l'organisateur sont partagées.
- Le mot de passe n'est **jamais** enregistré dans le dépôt. Sur chaque PC, une clé locale est gardée dans `data/`, un dossier qui n'est pas partagé.
- **Le dépôt doit rester public** pour que l'installation fonctionne sans compte GitHub. C'est pourquoi le mot de passe doit être long : utilisez le bouton « Générer ».
- **Après l'événement, ou si le mot de passe a circulé trop largement** : dans *Paramètres*, cliquez sur *Se déconnecter*, supprimez `config/comptes.enc`, créez une nouvelle clé chez Upload-Post (et supprimez l'ancienne), collez-la et générez un nouveau mot de passe.

> **Historique non partagé** : chaque PC a son propre historique. Coordonnez-vous pour ne pas publier deux fois la même chose. Toutes les publications, de tous les PC, sont visibles dans le tableau de bord d'Upload-Post.

> **Publications programmées** : si la date est à plus de 5 minutes, la publication est envoyée **tout de suite** à Upload-Post avec sa date. Elle partira **même si le PC est éteint**. Le bouton *Annuler* de l'historique l'annule aussi chez Upload-Post.

---

## Amélioration de la qualité : ce que fait l'application

| Étape | Images | Vidéos |
|---|---|---|
| Correction de base | orientation EXIF, conversion en sRGB, transparence → fond blanc, HEIC iPhone | conversion HDR → SDR (vidéos iPhone), rotation |
| Stabilisation | — | vid.stab en 2 passes (zoom automatique minimal) |
| Agrandissement IA | Real-ESRGAN ×4, si la résolution est trop faible pour la cible | Real-ESRGAN ×4 image par image, si nécessaire |
| Retouches | débruitage, tonalité automatique douce, couleurs, netteté après redimensionnement | débruitage, netteté, contraste et saturation légers |
| Format final | Instagram : 1080 px de large, ratio ramené entre 4:5 et 1,91:1 avec **fond flouté** (pas de recadrage). Facebook : 2048 px. Stories : 1080×1920. JPEG qualité 95, sans sous-échantillonnage des couleurs | H.264 High, CRF 17, débit max. 20 Mbit/s, AAC 48 kHz 192 kbit/s, *faststart*. Reels et stories : 1080×1920 avec fond flouté si besoin |

L'IA ne s'applique que lorsque c'est utile, c'est-à-dire quand le fichier doit être agrandi de plus de 10 %. Elle fonctionne avec n'importe quelle carte graphique compatible Vulkan (NVIDIA, AMD, Intel, y compris intégrée). **Les vidéos peuvent prendre du temps** : l'application affiche le temps restant estimé. Si l'IA ne peut pas tourner sur le PC, l'application le signale et utilise un agrandissement classique de haute qualité.

---

## Limites à connaître

- **Instagram** : 10 éléments par carrousel, 2200 caractères et 30 hashtags par légende, 100 publications par 24 h. Les stories n'affichent pas de légende.
- **Durées vidéo** : Reels Instagram de 3 s à 15 min, Reels Facebook de 3 à 90 s, stories de 60 s au maximum.
- **Facebook** ne mélange pas photos et vidéos dans une même publication. Les photos forment une publication, et chaque vidéo une publication séparée.
- Les fichiers (déjà améliorés) **transitent par Upload-Post**, qui les publie sur Instagram et Facebook.
- Upload-Post applique aussi ses propres limites d'usage (de l'ordre de 50 publications par jour sur Instagram et 25 sur Facebook).

---

## Fichiers et dossiers

| Dossier | Contenu | Synchronisé ? |
|---|---|---|
| `app/` | code de l'application | oui |
| `config/` | comptes chiffrés + hashtags | oui (automatiquement) |
| `data/` | base locale, fichiers traités, journal `app.log` | non |
| `tools/` | FFmpeg et Real-ESRGAN (téléchargés automatiquement) | non |

En cas de problème, le détail des erreurs se trouve dans `data/app.log`.
