import asyncio
import ipaddress
import re
import time
from datetime import date
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web

from dashhub import keyart
from dashhub.api import Plugin, action, field, preset, read_capped

BAD = (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError, TypeError, AttributeError, LookupError)
UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
LIMIT = 200
KNOWN = 5000
STATS_EVERY = 300
LIST_EVERY = {"random": 1800}
MAX_PICTURE = 12 << 20
PICTURES = ("image/jpeg", "image/png", "image/webp")
SIZES = ("thumbnail", "preview")
SOURCES = [["random", "immich.random"], ["recent", "immich.recent"], ["favorites", "immich.favorites"], ["memories", "immich.memories"],
           ["album", "immich.album"], ["person", "immich.person"]]


def source_fields(default):
    return [
        field("source", "immich.photos_to_show", kind="select", default=default, choices=SOURCES),
        field("album", "immich.album", kind="remote", url="/p/immich/albums", custom=True, when="source=album"),
        field("person", "immich.person", kind="remote", url="/p/immich/people", custom=True, when="source=person"),
    ]


def source_of(w):
    source = w.get("source") or ("recent" if w.get("type") == "immich.grid" else "random")
    return f"{source}:{str(w.get(source) or '').strip()}" if source in ("album", "person") else source


class ImmichError(Exception):
    def __init__(self, kind):
        super().__init__(kind)
        self.kind = kind


def server_url(text):
    text = str(text or "").strip().rstrip("/").removesuffix("/api")
    try:
        parts = urlsplit(text)
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.query or parts.fragment:
        return ""
    if parts.scheme == "http":
        # The key can be read on the way over http, so a public address typed as a number is refused.
        try:
            ip = ipaddress.ip_address(parts.hostname)
        except ValueError:
            return text
        if not (ip.is_private or ip.is_loopback or ip.is_link_local):
            return ""
    return text


def clean(text, limit=200):
    return "".join(c for c in str(text or "") if c.isprintable()).strip()[:limit].rstrip()


def shape(node):
    if not isinstance(node, dict) or node.get("type") != "IMAGE" or node.get("isTrashed") or not UUID.fullmatch(str(node.get("id"))):
        return None
    exif = node.get("exifInfo") if isinstance(node.get("exifInfo"), dict) else {}
    return {"id": node["id"], "date": str(node.get("localDateTime") or node.get("fileCreatedAt") or "")[:10], "fav": bool(node.get("isFavorite")),
            "place": ", ".join(p for p in (clean(exif.get("city"), 60), clean(exif.get("country"), 60)) if p),
            "text": clean(exif.get("description"))}


class Immich(Plugin):
    id = "immich"
    scope = "network"
    name = "immich.name"
    description = "immich.description"
    icon = "image"
    keywords = ["Immich", "photos", "photo frame", "Google Photos"]
    opt_in = True
    on_demand = True
    reads = ()
    interval = 15
    setup_help = "immich.api_key_help"
    settings = [
        field("url", "immich.address", setup=True, default="http://localhost:2283", help="immich.address_help"),
        field("key", "immich.api_key", kind="secret", required=True, help="immich.api_key_help"),
    ]
    widgets = [
        dict(type="immich.frame", may=["immich.favorite"], label="immich.photo_frame", icon="image", w=6, h=4, fields=[
            *source_fields("random"),
            field("every", "immich.seconds_per_photo", kind="number", default=20),
            field("shuffle", "immich.shuffle", kind="bool", default=True),
            field("fit", "immich.fit", kind="select", default="cover", choices=[["cover", "immich.fill_the_frame"], ["contain", "immich.whole_photo"]]),
            field("caption", "immich.show_date_and_place", kind="bool", default=True),
            field("heart", "immich.show_heart", kind="bool", default=True),
        ]),
        dict(type="immich.grid", may=["immich.favorite"], label="immich.photo_grid", icon="grid", w=6, h=4, fields=source_fields("recent")),
        dict(type="immich.library", may=[], label="immich.library", icon="disk", w=4, h=3, fields=[]),
    ]
    presets = [
        preset("immich.memories", "history", "immich.frame", w=6, h=4, source="memories"),
        preset("immich.favorites", "heart", "immich.frame", w=6, h=4, source="favorites"),
        preset("immich.photo_count", "image", "value", text="{immich.photos}", label="immich.photos", icon="image"),
        preset("immich.storage_used", "disk", "gauge", w=4, h=2, path="immich.disk"),
    ]
    stream_deck_support = {"immich.frame": "simple", "immich.grid": "simple", "immich.library": "full"}

    async def start(self):
        self._reset()
        self._publish()

    async def configure(self):
        self._reset()

    def _reset(self):
        self.problem = "setup"
        self.lists, self.read_at, self.known, self.stats, self.stats_at = {}, {}, {}, {}, None

    def status(self):
        if self.problem == "ready":
            return None
        return ("warn" if self.problem == "setup" else "error", self.t(f"immich.problem_{self.problem}"),
                "key" if self.problem in ("auth", "forbidden") else "url")

    async def _call(self, method, path, params=None, body=None, picture=False):
        text = str(self.config.get("url") or "").strip()
        key = str(self.config.get("key") or "").strip()
        if not text or not key:
            raise ImmichError("setup")
        if not (base := server_url(text)):
            raise ImmichError("address")
        if not key.isascii() or not key.isprintable():
            raise ImmichError("auth")
        try:
            # A redirect could carry the key to another server.
            async with self.http.request(method, f"{base}/api{path}", params=params, json=body, headers={"x-api-key": key}, allow_redirects=False) as r:
                if r.status >= 300:
                    raise ImmichError({401: "auth", 403: "forbidden", 400: "missing", 404: "missing", 405: "missing"}.get(
                        r.status, "redirect" if r.status < 400 else "server"))
                if not picture:
                    return await r.json()
                kind = r.content_type
                data = await read_capped(r, MAX_PICTURE)
                if kind not in PICTURES or len(data) > MAX_PICTURE:
                    raise ImmichError("server")
                return data, kind
        except aiohttp.ContentTypeError:
            raise ImmichError("not_immich") from None
        except BAD:
            raise ImmichError("off") from None

    async def _albums(self):
        found = await self._call("GET", "/albums")
        try:
            # Up to Immich 2, the albums other people share come in a list of their own.
            found += await self._call("GET", "/albums", {"shared": "true"})
        except ImmichError as e:
            if e.kind != "missing":
                raise
        return list({a["id"]: clean(a.get("albumName")) or "?" for a in found}.items())

    async def _people(self):
        found = await self._call("GET", "/people", {"size": 500, "withHidden": "false"})
        return [(p["id"], name) for p in found["people"] if (name := clean(p.get("name")))]

    async def _pick(self, chosen, options):
        if UUID.fullmatch(chosen):
            return chosen
        found = next((i for i, name in await options() if name.casefold() == chosen.casefold()), None) if chosen else None
        if not found:
            raise ImmichError("missing")
        return found

    async def _read(self, source):
        # shortcut: Immich 3.2 deprecated these flat filters for "filter", move to it once Immich 3.1 and older no longer matter
        kind, _, chosen = source.partition(":")
        wanted = {"type": "IMAGE", "withExif": True, "size": LIMIT}
        if kind == "memories":
            memories = await self._call("GET", "/memories", {"for": date.today().isoformat(), "type": "on_this_day"})
            return [a for m in memories for a in m["assets"]][:LIMIT]
        if kind == "random":
            return await self._call("POST", "/search/random", body={**wanted, "visibility": "timeline"})
        if kind == "album":
            wanted["albumIds"] = [await self._pick(chosen, self._albums)]
        else:
            wanted["visibility"] = "timeline"
            if kind == "person":
                wanted["personIds"] = [await self._pick(chosen, self._people)]
            elif kind == "favorites":
                wanted["isFavorite"] = True
        return (await self._call("POST", "/search/metadata", body=wanted))["assets"]["items"]

    async def _optional(self, path):
        try:
            return await self._call("GET", path)
        except ImmichError as e:
            if e.kind in ("forbidden", "missing"):
                return {}
            raise

    async def poll(self):
        now = time.monotonic()
        try:
            if self.stats_at is None or now - self.stats_at >= STATS_EVERY:
                version = await self._call("GET", "/server/version")
                if "major" not in version:
                    raise ImmichError("not_immich")
                counts, disk = await self._optional("/assets/statistics"), await self._optional("/server/storage")
                self.stats = {"photos": counts.get("images"), "videos": counts.get("videos"), "disk_used": disk.get("diskUseRaw"),
                              "disk_size": disk.get("diskSizeRaw"), "disk": round((disk.get("diskUsagePercentage") or 0) / 100, 4) if disk else None}
                self.stats_at = now
            placed = {source_of(w) for w in self.deck_widgets("frame", "grid")}
            self.lists = {s: photos for s, photos in self.lists.items() if s in placed}
            today = date.today()
            for source in placed:
                day, at = self.read_at.get(source, (None, 0))
                if source in self.lists and day == today and now - at < LIST_EVERY.get(source, 300):
                    continue
                try:
                    self.lists[source] = [p for a in await self._read(source) if (p := shape(a))]
                except ImmichError as e:
                    if e.kind != "missing":
                        raise
                    self.lists[source] = None
                self.read_at[source] = (today, now)
            self.problem = "ready"
        except ImmichError as e:
            self.problem = "not_immich" if e.kind == "missing" else e.kind
        except BAD:
            self.problem = "not_immich"
        self._publish()

    def _publish(self):
        # The photos already listed stay in place when the server stops answering, so a frame doesn't go blank on a short cut.
        for photos in self.lists.values():
            for p in photos or ():
                self.known.pop(p["id"], None)
                self.known[p["id"]] = True
        for old in list(self.known)[:-KNOWN]:
            del self.known[old]
        self.publish({"connected": self.problem == "ready", "problem": "" if self.problem == "ready" else self.problem, **self.stats})
        self.publish(self.lists, part="photos")

    def routes(self):
        return [("GET", "albums", self._albums_route), ("GET", "people", self._people_route), ("GET", "photo", self._photo)]

    async def _options(self, req, read, icon):
        if req.get("role") != "admin":
            raise web.HTTPForbidden()
        try:
            found = await read()
        except (ImmichError, *BAD):
            found = []
        return web.json_response([{"value": i, "label": name, "icon": icon} for i, name in sorted(found, key=lambda f: f[1].casefold())])

    async def _albums_route(self, req):
        return await self._options(req, self._albums, "album")

    async def _people_route(self, req):
        return await self._options(req, self._people, "user")

    async def _photo(self, req):
        # Only the photos a widget lists: a screen can't use this route to browse the library.
        photo, size = req.query.get("id"), req.query.get("size", "thumbnail")
        if photo not in self.known or size not in SIZES:
            raise web.HTTPNotFound()
        try:
            data, kind = await self._call("GET", f"/assets/{photo}/thumbnail", {"size": size}, picture=True)
        except ImmichError:
            raise web.HTTPNotFound() from None
        return web.Response(body=data, content_type=kind, headers={"Cache-Control": "private, max-age=86400"})

    @action("favorite", "immich.add_or_remove_favorite", icon="heart", hidden=True, fields=[
        field("photo", "immich.photo"), field("on", "immich.favorite", kind="bool", default=True)])
    async def favorite(self, photo="", on=True):
        if photo not in self.known:
            raise RuntimeError(self.t("immich.photo_not_found"))
        body = {"isFavorite": bool(on)}
        try:
            try:
                await self._call("PATCH", f"/assets/{photo}", body=body)
            except ImmichError as e:
                if e.kind != "missing":
                    raise
                # Up to Immich 3, this was a PUT.
                await self._call("PUT", f"/assets/{photo}", body=body)
        except ImmichError as e:
            raise RuntimeError(self.t({"forbidden": "immich.key_cannot_edit", "missing": "immich.photo_not_found"}.get(
                e.kind, f"immich.problem_{e.kind}"))) from None
        self.lists = {s: photos and [{**p, "fav": bool(on)} if p["id"] == photo else p for p in photos] for s, photos in self.lists.items()}
        self.read_at.pop("favorites", None)
        self._publish()

    def stream_deck(self, w, wide, high):
        s = self.host.state.get("immich") or {}
        if w.get("type") == "immich.library":
            if s.get("photos") is None:
                return keyart.away("image")
            faces = [keyart.big(keyart.fmt(s["photos"]), self.t("immich.photos")), keyart.big(keyart.fmt(s["videos"]), self.t("immich.videos"))]
            if s.get("disk") is not None:
                faces.insert(1, keyart.big(f"{s['disk']:.0%}", self.t("immich.storage"), bar=s["disk"]))
            return {"faces": faces[:wide * high]}
        photos = (self.host.state.get("immich_photos") or {}).get(source_of(w))
        if not photos:
            return keyart.away("image")
        turn = int(time.time() // 20) if w.get("type") == "immich.frame" else 0
        port = self.host.settings["port"]
        return {"faces": [{"t": "cover", "icon": "image", "src": keyart.image(f"http://127.0.0.1:{port}/p/immich/photo?id={photos[(turn + i) % len(photos)]['id']}")}
                          for i in range(min(wide * high, len(photos)))]}
