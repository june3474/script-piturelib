# PictureLib

PictureLib is a Kodi add-on that keeps its own SQLite library of the pictures and short video clips in your picture sources. It offers browsing by folder, last folder, date, and place; user albums; lookup paths for skins and other add-ons; and an enhanced recursive slideshow.

**PictureLib never creates, modifies, or deletes your original picture or video files or folders.**

## Key features

- Recursive scanning of the local and network picture sources registered in Kodi
- A separate SQLite library for the metadata of scanned images and video clips
- Browsing by folder, last folder (the folder that directly contains a picture), year, and place
- Albums that you build from selected members or from conditions
- More refined slideshows of folders and albums
- Lookup paths (a plugin source) that let skins and other add-ons list your pictures
- Manual and automatic library updates, including scheduled runs from outside Kodi (for example with `cron`)
- Export and import of the library and user albums

## Supported environments

- Supported: Kodi 20 Nexus or later, on any operating system
- Minimum Python version: 3.8 (the add-on uses no newer syntax)
- Minimum SQLite version: 3.31
- Tested on: Gentoo Linux with Kodi 21.3 and the Estuary skin

The add-on is written to accommodate Kodi 20+, other operating systems, other devices, and other skins, but its actual behavior and performance on them are not guaranteed.

## Supported media

| Type | Extensions |
|---|---|
| Images | `.jpg`, `.jpeg`, `.png`, `.gif`, `.bmp` |
| Video clips | `.mov`, `.mp4`, `.mkv` |

## 1. Installation

### 1-1. Git clone (recommended)

1. Clone the repository into the `addons` directory inside the [Kodi data folder](https://kodi.wiki/view/Kodi_data_folder).

   ```bash
   cd ~/.kodi/addons
   git clone https://github.com/june3474/script.picturelib.git
   ```

   In this example, `~/.kodi` is the Kodi data folder of a typical Linux installation. On other platforms, such as Windows, macOS, or Android, use the corresponding folder.

2. Restart Kodi. On startup, Kodi may ask whether to enable the new add-on. If you choose **Yes**, the add-on's settings window opens; closing that window with Back leaves the add-on disabled. If the add-on is disabled, open **Add-ons → My add-ons → Picture add-ons → PictureLib** and choose **Enable**.

### 1-2. Install from ZIP

1. Download the **Source code (zip)** file of the version you want from **Releases** in the GitHub repository.
2. In Kodi, turn on **Unknown sources** under **Settings → System → Add-ons**.
3. Open **Settings → Add-ons → Install from zip file** and select the downloaded ZIP file. The add-on is ready to use as soon as it is installed.

The ZIP contains only these runtime files:

```text
script.picturelib-<version>/
├── addon.xml
├── default.py
├── service.py
├── context_library.py
├── context_slideshow.py
├── README.md
├── LICENSE.txt
└── resources/
```

## 2. Usage

PictureLib's main job is to keep a library of information about the picture files and folders registered in Kodi. Open its settings from **Add-ons → Picture add-ons → PictureLib**.

### 2-1. Creating the library for the first time

Right after PictureLib is installed or enabled, or when Kodi starts, PictureLib looks in the [Addon userdata folder](https://kodi.wiki/view/Userdata) for the library file (`MyPictures.db`). If the file does not exist yet and at least one picture source can be scanned, PictureLib asks whether to scan the current picture sources (recursively) and build the library.

- **Yes:** Scans all picture sources. You can cancel from the progress window. If you cancel while files are being processed, what has already been saved stays in the library.
- **No** (or going back): Creates an empty library and does not ask again. You can add pictures later as described in 2-2.

If **Update library on startup** is turned on, PictureLib does not ask; the automatic update (2-2-3) builds the library instead.

### 2-2. Managing the library

#### 2-2-1. Scanning and adding files

- **Scan a folder:** In Kodi's Pictures window, open the context menu of a picture source or of a folder below it and choose **PictureLib… → Scan recursively**. PictureLib checks everything under the selected path, registers new files, and updates the metadata of changed files.
- **Add a single file:** Open the file's context menu and choose **PictureLib… → Add to PictureLib**.

A scan only adds or updates the record (the stored information) of each picture file it finds; it never removes records that have become invalid. **Exclude video clips when scanning** only stops new video clips from being added; the records of clips already in the library stay.

Scans can also be narrowed with the settings for excluding video clips, file and path globs, excluded paths, and location information. Picture sources that use database-style paths such as `plugin://`, `upnp://`, `addons://`, and `videodb://` are not scanned.

A file whose name matches a pattern in **Library → Exclude from scanning → File (glob)** is not scanned. The default is `folder.jpg|landscape.*|thumb.*|*-thumb.*|poster*|fanart*`, which keeps folder art, media-center artwork and per-file thumbnails such as `clip-thumb.jpg` out of the library; whether letter case matters is set by the **Case sensitive** option. `poster*` and `fanart*` also match your own pictures whose names start with "poster" or "fanart"; remove those patterns if you want such pictures scanned.

A pattern in **Path (glob)** excludes a matching folder and everything below it. The default is `thumb*|.thumb*`, which keeps thumbnail folders out of the library: every folder whose name starts with "thumb" or ".thumb" is excluded, at any depth and, by default, in any letter case. The root folder of a picture source is never matched itself. If you keep your own pictures in such a folder, remove or change the pattern.

File and path patterns also apply to pictures already in the library: the next library cleanup or automatic update removes the records that match (2-2-2).

#### 2-2-2. Removing records

Only library records are removed; your original files are never touched.

- **Remove pictures or folders (manual)**
  - In Kodi's Pictures window, open the context menu of a picture file or folder and choose **PictureLib… → Remove from PictureLib**. For a folder, all records under it are removed.
  - The confirmation dialog shows how many records will be removed and which albums are affected. Choosing **Remove** lets the next scan register the files again, while **Remove, never add again** also adds the path to the excluded paths, so later scans skip it. To stop excluding a path, remove it under **Library → Manage excluded paths** in the settings.
- **Clean the library (manual)**
  - Run **Library → Clean library** in the settings. PictureLib looks for records whose files can no longer be found in the current picture sources, for records of picture sources you removed from Kodi, and for records that match the current file and path patterns under **Exclude from scanning**. It shows what will be removed and which albums are affected, and removes the records after you confirm.
  - Records of inaccessible picture sources, such as a disconnected SMB share, are removed only if they match an exclusion pattern. Records of an empty picture source (possibly an unmounted drive) are listed for removal, with a warning. Records of picture sources that have sharing turned off or are currently locked are not checked either, and are removed only if they match an exclusion pattern.
- **Automatic removal**
  - In the cleanup stage of the automatic update (2-2-3), PictureLib removes the records of files that no longer exist, of picture sources removed from Kodi, and of files that match the current exclusion patterns.
  - When **Confirm before deleting during automatic update** (default: on) is on, PictureLib shows a summary and asks first. If you answer **No**, or do not answer within 60 seconds, nothing is removed. When it is off, or the update was started with `confirm=false`, the records are removed without asking, including those that match an exclusion pattern.
  - Records of inaccessible or empty picture sources are not removed automatically unless they match an exclusion pattern, because the source may only be temporarily unmounted or unreachable.

#### 2-2-3. Updating (scan + clean)

- **Manual:** Run a recursive scan (2-2-1), then clean the library (2-2-2).
- **Automatic**
  - **When Kodi starts:** If **Library → Update library on startup** (default: off) is on, PictureLib scans all picture sources and then cleans the library every time Kodi starts, including when the add-on is re-enabled or updated. Turning the setting on does not start an update right away.
  - **At a scheduled time:** While Kodi is running, you can start the same update with `kodi-send`, even if the setting above is off. This `crontab` entry runs it every day at 3:00 a.m.:

    ```text
    0 3 * * * kodi-send --action='RunScript(script.picturelib,action=update,confirm=false)'
    ```

  - If **Confirm before deleting during automatic update** is on, a dialog asks you whether to remove the records. When you start an update with `kodi-send` as above, the `confirm` argument decides whether to ask, and it takes precedence over **Confirm before deleting during automatic update**: `confirm=false` removes records without asking, and `confirm=true` asks even if the setting is off. Without the argument, the setting decides.
  - When an update finishes, PictureLib reports the added, updated, and removed counts. If another library task is running, the update starts after it finishes. `kodi-send` does not return a result, so check the Kodi log for the outcome.

#### 2-2-4. Backup and restore

##### Backup

The library database is located in your Kodi profile:

```text
special://profile/addon_data/script.picturelib/MyPictures.db
```

`special://profile/` is Kodi's user data folder. For the default profile, it is `~/.kodi/userdata/` on Linux and `%APPDATA%\Kodi\userdata\` on Windows.

Before an import, and before an add-on update changes the structure of the library, PictureLib makes a backup in the following directory and keeps only the three newest:

```text
special://profile/addon_data/script.picturelib/backups/
```

A backup file is named `MyPictures-<date>-<time>-<reason>.db`, where `<reason>` is `import` (before an import) or `migrate` (before a structure change).

##### Restore

Restoring a backup puts the library back in the state it had when the backup was made.

1. Quit Kodi completely.
2. In `addon_data/script.picturelib/backups/`, choose the database backup to restore.
3. Set the existing database aside somewhere safe, then copy the chosen backup to `addon_data/script.picturelib/MyPictures.db`.
4. Delete `MyPictures.db-wal` and `MyPictures.db-shm` in the same directory.
5. Start Kodi again.

Never replace the database, WAL, or SHM files while Kodi is running.

#### 2-2-5. Export, import, and other settings

- **Export and import:** **Library → Export** saves the library records and the user albums to a single file. **Import** merges the contents of such a file into the current library; it shows a summary first and asks you to confirm. Records of pictures that are not in the current picture sources, or that cannot be accessed, are skipped.
- **Other options:** You can also set **Use Exif location**, **Convert latitude/longitude to country/city**, the number of items shown in the recently added and random lists (this applies to both picture lists and album lists), and the excluded paths (**Manage excluded paths**). Turning **Use Exif location** off hides location information immediately and erases it at the next scan. The place lists appear only when **Convert latitude/longitude to country/city** is on as well.

### 2-3. Albums

- **What is an album?** An album is a logical collection for viewing pictures together. PictureLib provides **system albums**, and you create **user albums**. User albums come in two kinds: a **standard album**, which has individually chosen members (picture files, picture folders, and other user albums), and a **smart album**, whose members are the pictures that match a set of conditions.
- **What are albums for?** An album gathers pictures scattered across different picture sources and folders into one list. It lets you reuse a set of pictures you open often, and the same selection is available in Kodi's picture lists, skin widgets, and recursive slideshows. When a folder or a referenced album changes, every album that includes it changes too.
- **Managing albums:** Create, view, edit, and delete user albums under **Album → Open album manager** in the settings. In the album manager's **System** group, the five **system albums** (All pictures, Recently added pictures, Random pictures, and so on) and the **album nodes** (seven, including Albums by years and Albums by places; six if **Use Exif location** or **Convert latitude/longitude to country/city** is off) cannot be edited or deleted. An album node does not open pictures; it opens a list of albums or folders (for example, Albums by years).
  When **Delete empty albums automatically** (default: on) is on, deleting pictures or albums also deletes every user album that is left empty, including albums that were already empty. An empty album is a standard album with no members or a smart album with no conditions (a media type alone does not count); an album that has members or conditions is not empty even if it shows no pictures, and is never deleted automatically. Saving an album never deletes albums. When a confirmation dialog appears, it lists the albums that will be deleted along with them.
- **The path condition of a smart album:** A smart album can pick a folder under your picture sources. A folder is picked in a window that lists your picture sources first and then their subfolders (folders only).
  - **Items are under** the folder: the pictures of that folder and all of its subfolders as one flat list. It combines with the other conditions, and the album's sort order and item limit apply.
  - **Items are in** the folder: the folder as the Pictures window shows it, that is, its subfolders followed by the pictures directly in it. Open a subfolder to go deeper. This condition must be the album's only condition, and the item limit does not apply. The sort order applies to the pictures directly in the folder: the subfolders stay first, by name, and the list of a subfolder you open is in path order. PictureLib's recursive slideshow of the album plays the pictures of all levels in the sort order. You can still choose a media type: **Pictures** or **Videos** keeps all the subfolders and shows only that kind of file, all the way down. The item count of the album includes the subfolders (2 subfolders and 4 pictures are 6 items).
  - If the folder disappears, PictureLib removes the condition the next time you clean the library or the automatic update runs. A folder that still exists but is empty, or one on a picture source that is offline or not mounted, keeps the condition. If it was the album's only condition, the album becomes empty and **Delete empty albums automatically** decides what happens to it.
- **Sorting a picture list:** In the Pictures window, Kodi's sort button orders a PictureLib picture list by **Default** (the list's own order), **Name**, **Path**, **Size**, or **Date** (the date PictureLib keeps for every picture: the time taken or, without one, the earlier of the file time and the time it was added). Kodi remembers the choice for each list. This changes only what you see: which pictures a smart album holds, and PictureLib's recursive slideshow, still follow the album's own sort order.

### 2-4. Recursive slideshow

PictureLib adds **Recursive slideshow(PictureLib)** to the context menu of folders in Kodi's Pictures window and of PictureLib albums. Turn off **Tools → Add recursive slideshow(PictureLib) context menu** in the settings to hide this item.

Kodi's standard slideshow and PictureLib's slideshow differ as follows:

| Item | Kodi standard slideshow | PictureLib slideshow |
|---|---|---|
| What it plays | Scans the current directory recursively itself, or plays a plugin album list as it is | The pictures under a folder registered in the PictureLib library, or the final result of an album |
| Order | The order in which Kodi reads the directory | Natural path order for folders, member order for standard albums, each album's own sort order for system and smart albums |
| Duplicates | When Kodi scans a regular folder itself, it does not remove the duplicates that nested sources and albums can cause. For a PictureLib album, it uses the plugin list as already resolved | Sends Kodi a final list in which each file appears only once |
| Inaccessible items | When Kodi scans a regular folder itself, it does not run PictureLib's final validity check. A PictureLib album list has already left out inaccessible items when it was looked up | Checks items before playback and leaves out any that are inaccessible. For a long network list, once 100 items have been verified, it adds some of the remaining items unchecked so that playback starts sooner |
| Videos | If you turn off Kodi's **Settings → Media → Pictures → Show video files in listings** (default: on), videos are left out of folders. The setting does not affect a recursive slideshow of a plugin album list | Follows **Exclude videos from slideshow** (default: on) and tells you how many videos were left out |
| Empty result | Gives no feedback | Does not start playback, and tells you there is nothing to show |

## 3. Skin and add-on integration

A Kodi plugin add-on normally provides media lists to skins and other add-ons through paths that start with `plugin://`. PictureLib offers such paths too, called lookup paths. Because you can already open the picture lists you want through system albums and user albums, you will rarely need to use lookup paths directly.

### 3-1. Lookup paths

PictureLib's lookup paths start with this base address:

```text
plugin://script.picturelib
```

The paths below start with `/v2/`. The `/v1/` paths of earlier releases still work, with the same rest of the path and the same parameters, and are kept for at least one more release. `/v1/` differs from `/v2/` in two ways: the picture of a folder item is always its representative picture, and picture items also carry the `picturelib.added_at` property.

**Main paths (base address + rest of the path):**

| Path | Result |
|---|---|
| `/v2/` | The Albums, Folders, Last folders, Dates, and Places entries (four if Places is hidden) |
| `/v2/albums` | The seven album nodes (six if Places is hidden), then all your user albums |
| `/v2/albums?id=<public-id>` | One album or album node. A smart album whose path condition is **are in** returns the same list as `/v2/folders?path=` (subfolders, then pictures), filtered by its media type |
| `/v2/albums?name=<name>` | One user album, by its name |
| `/v2/folders` | Picture sources and their folder hierarchy |
| `/v2/lastfolders` | Pictures grouped by the name of their last folder, one folder per name |
| `/v2/dates` | Pictures grouped by the year of their representative date, one folder per year |
| `/v2/dates?year=<year>` | The pictures whose representative date falls in that year (a four-digit year, for example `year=2024`) |
| `/v2/places` | Pictures grouped by city, one folder per city |

- **Parameters**

  - **Common parameters:** Lists of pictures accept `limit` (how many items to return; 1–10000, default 10000) and `offset` (where to start; 0 or more, default 0). Lists that contain only folders or albums ignore them. In `/v2/folders?path=`, which mixes folders and pictures, they apply to the pictures only, and the folders are listed only when `offset` is omitted or `0`.

    ```text
    # The 20 most recently added pictures
    plugin://script.picturelib/v2/albums?id=system.recently-added&limit=20

    # 100 pictures from 2024, starting with the 101st
    plugin://script.picturelib/v2/dates?year=2024&limit=100&offset=100
    ```

  - **Path-specific parameters:**
    - **Albums (`/v2/albums`)** take `id` or `name` and return that album's list. Open system albums and album nodes by `id`, and user albums by `name` (a user album can also be opened by its `id`). If both are given, `id` is used and `name` is ignored.
      - **Public IDs (`id=<public-id>`)**
        - System albums: `system.all-pictures`, `system.all-videos`, `system.all-media`,
          `system.recently-added`, `system.random`
        - Album nodes: `system.all-albums`, `system.system-albums`, `system.user-albums`,
          `system.recently-added-albums`, `system.random-albums`, `system.albums-by-years`,
          `system.albums-by-places`
      - **User album names (`name=<name>`)**: the album's name as you typed it in the album manager. It is compared the way PictureLib compares album names: spaces at the start and end are ignored, upper and lower case are the same, and a Korean name typed in either Unicode form (NFC or NFD) matches. System albums and album nodes cannot be opened by name. If you rename an album, paths that use the old name stop matching, while its public ID does not change, so use `id` for a path that must survive a rename. If no user album matches, the list is empty and a warning is written to the log.
    - **Folders (`/v2/folders`)** take `path` and return the immediate subfolders of that folder plus the pictures directly in it. They also take an optional `media` (`image` or `video`): the subfolders are always listed, but only that kind of file is, and the subfolder items carry the same `media`, so the lists below them are filtered too.
    - `/v2/lastfolders` takes `name`, `/v2/dates` takes `year`, and `/v2/places` takes `country` and `city`; each returns the matching pictures.

    ```text
    # Parameter values are URL-encoded as UTF-8.

    # A system album or an album node: by public ID
    plugin://script.picturelib/v2/albums?id=system.recently-added

    # A user album named "Trip 2024": by name
    plugin://script.picturelib/v2/albums?name=Trip%202024

    # The same album by its public ID (it does not change when the album is renamed)
    plugin://script.picturelib/v2/albums?id=<public-id>

    # The immediate subfolders of /home/user/Pictures/2024 and the pictures directly in it
    # (For path, use the picturelib.folder_path value of a folder item in the /v2/folders list.)
    plugin://script.picturelib/v2/folders?path=%2Fhome%2Fuser%2FPictures%2F2024

    # The same, but with the subfolders and only the videos directly in the folder
    plugin://script.picturelib/v2/folders?path=%2Fhome%2Fuser%2FPictures%2F2024&media=video

    # Pictures whose last folder is named "여행" (Korean for "trip")
    plugin://script.picturelib/v2/lastfolders?name=%EC%97%AC%ED%96%89

    # Pictures from 2024
    plugin://script.picturelib/v2/dates?year=2024

    # Pictures taken in Seoul, South Korea
    plugin://script.picturelib/v2/places?country=South%20Korea&city=Seoul
    ```

**Pictures of folder items**

In `/v2/folders`, and for the folder items of an **are in** smart album, `thumb` and `poster` follow the order Kodi uses for a regular picture folder. The first one that applies is used:

1. The folder's own `folder.jpg` (upper or lower case), as the last scan saw it
2. Kodi's composite of four pictures, if four or more pictures are directly in the folder (Kodi 21 or newer)
3. The first picture by name, if one to three pictures are directly in the folder
4. The representative picture, taken from the folder and its subfolders
5. Otherwise, no picture

- Steps 1–3 are skipped when Kodi's **Settings → Media → Pictures → Automatically generate thumbnails** is off.
- `fanart` is always the representative picture.
- A `folder.jpg` that you add or remove takes effect after the next scan.
- Kodi reads the folder itself and picks the four pictures of a composite at random, so a picture that is excluded from the library can appear in it. When a scan finds that the picture files of a folder changed, PictureLib deletes the cached composite so that Kodi makes a new one. A folder list that is on screen during the scan keeps the old image until you leave it.

### 3-2. Refreshing skin widgets

The value of the Home window property `PictureLib.LibraryVersion` changes whenever an album or the library changes. A skin can append this value to a widget path to make the list reload. PictureLib does not use the value of the `reload` parameter itself; Kodi reloads the list because the changed value makes the path different.

```text
plugin://script.picturelib/v2/albums?id=system.recently-added&limit=20&reload=$INFO[Window(Home).Property(PictureLib.LibraryVersion)]
```

### 3-3. Script actions

Run an action with `RunScript(script.picturelib,action=<action>)`. Unlike the lookup paths above, these actions are not guaranteed to stay compatible between PictureLib versions.

| Action | What it does |
|---|---|
| `settings` | Opens the settings window |
| `albums` | Opens the album manager |
| `manage_exclusions` | Manages the excluded paths |
| `clean` | Cleans the library (removes records after confirmation) |
| `update` | Scans all picture sources, then cleans the library (2-2-3). `confirm=true` and `confirm=false` decide whether to ask before removing |
| `export` | Exports the library and user albums |
| `import` | Imports an exported file |

## 4. Network picture sources and known limitations

- An external `plugin://` list returns only paths with the credentials stripped. To open pictures from SMB or similar sources through an external list, Kodi's password store must hold the credentials. Enter the user name and password in Kodi's **Add network location...**, or choose to save the password in the login dialog.
- A path that carries its credentials only in the source URL (`smb://user:pass@host/share/`) works for scans, validity checks, and PictureLib slideshows. However, if the password store has no entry for the same server, a skin or another add-on may be unable to open the items it receives in an external list.
- On a case-insensitive file system, if two picture sources differ only in letter case but point to the same place, the same file may be registered twice.
- Pictures in sources that have sharing turned off, or that are locked at the moment, do not appear in external `plugin://` lists or in PictureLib recursive slideshows. They reappear when the source is unlocked. Scans, export and import, and PictureLib's album manager are not affected. PictureLib cannot delete thumbnails that Kodi made, or lists that Kodi saved, before the restriction was applied.
- Scanning and opening lists can be much slower on network sources than on local ones, because Kodi checks each file and folder individually.
- How NFS, SFTP, and WebDAV paths behave in detail has not yet been verified on real devices.

PictureLib does not store or expose credentials contained in URLs in any database, export file, log, or external list that it writes itself. It cannot control Kodi's own files, so a source URL that contains credentials can remain in Kodi's debug log, and playing it in a slideshow can leave it in Kodi's databases as well (video playback history and thumbnails). Use the password store where possible, and check logs and Kodi profiles before sending them to anyone.

## 5. License and attribution

- Code, documentation, and other add-on files (except the items below): GPL-2.0-or-later
- Icons based on Ionicons: MIT License
- Offline place data: [GeoNames](https://www.geonames.org/) `cities15000` and `countryInfo`,
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

See [LICENSE.txt](LICENSE.txt) for the complete copyright notices and license texts.
