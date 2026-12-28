# Immich for DashHub

Show the photos of your [Immich](https://immich.app) server on a DashHub screen. An old phone, a tablet or a Nest Hub becomes a photo frame that plays your memories, an album, a person or your favorites.

![A photo frame, the latest photos, a memory from five years ago, favorites and the size of the library on a DashHub screen](screenshots/overview.png)

![A photo open in full screen, with its date and the favorite button](screenshots/photo.png)

## Widgets

| Widget | What it does |
|---|---|
| Immich photo frame | One photo at a time, with its date and place. You choose how long each one stays, and whether it fills the frame or shows whole. |
| Immich photo grid | Thumbnails to scroll through, the latest photos by default. |
| Immich library | How many photos and videos you have, and how full the server's disk is. |

The frame and the grid can each show random photos, the latest ones, your favorites, the photos taken on this day in past years, an album or a person. Tap a photo to open it in full screen, move to the next one, or add it to your Immich favorites with the heart. All the screens showing the same frame change photo together.

For buttons, gauges and automations, the extension gives `immich.photos`, `immich.videos`, `immich.disk` (0 to 1), `immich.disk_used`, `immich.disk_size` (bytes) and `immich.connected`.

## Set it up

1. In Immich, click your picture, then **Account Settings**, **API Keys**, **New API Key**.
2. Choose these permissions: `asset.read`, `asset.view`, `asset.statistics`, `asset.update`, `album.read`, `person.read`, `memory.read` and `server.storage`. Only the heart uses `asset.update`, so leave it out if you don't want screens to change your favorites.
3. In DashHub, open **Extensions**, turn on **Immich**, then enter the address you open Immich at and paste the key.
4. Add an Immich photo frame to a page. Photos show up within a few seconds.

## Good to know

- DashHub fetches the photos from your server and passes them to your screens. They go nowhere else, and the screens never get the key.
- Every screen allowed to see your DashHub can see the photos of the widgets you placed, view-only screens included.
- Archived photos stay out of the random, latest, favorite and person lists. They do show up in an album that contains them.
- Videos aren't played or listed. Each list holds up to 200 photos.
- On this day is empty on days when Immich has no memories for you.
- On Immich 2 and older, a shared album only shows your own photos and your partners' photos.

Tested on Immich 4.0.1. The calls also follow the published API of Immich 1.144, 2.7 and 3.4.

## Development

`python test_immich.py` runs the tests against a fake Immich server. It expects the DashHub source next to this folder's parent, or its path in `DASHHUB_SRC`.

This is a community extension, not made by the Immich team. The Immich logo belongs to its owners. The photos in the screenshots are CC0.
