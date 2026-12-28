import asyncio
import importlib.util
import json
import os
import re
import sys
import tempfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import aiohttp
from aiohttp import web

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(Path(os.environ.get("DASHHUB_SRC", HERE.parents[1] / "DashHub")) / "server"))
os.environ["DASHHUB_DATA"] = str(Path(tempfile.mkdtemp()).resolve())
spec = importlib.util.spec_from_file_location("immich_plugin", HERE / "plugin.py")
immich = importlib.util.module_from_spec(spec)
spec.loader.exec_module(immich)

KEY = "immichTestKey0123456789"
uid = lambda n: f"{n:08x}-1111-4111-8111-111111111111"
ALBUM, SHARED, PERSON = uid(900), uid(901), uid(902)
JPEG = b"\xff\xd8photo"


def photo(n, **more):
    return {"id": uid(n), "type": "IMAGE", "localDateTime": f"20{n:02d}-12-28T10:00:00.000Z", "isFavorite": False,
            "exifInfo": {"city": "Lyon", "country": "France", "description": "A\nwalk"}, **more}


class FakeImmich:
    def __init__(self):
        self.old, self.down, self.denied, self.calls, self.puts = False, False, set(), [], []

    async def handle(self, req):
        path, body = req.path, await req.json() if req.can_read_body else {}
        self.calls.append((req.method, path, body))
        if self.down:
            raise web.HTTPBadGateway()
        if path == "/api/server/version":
            return web.json_response({"major": 2 if self.old else 4, "minor": 0, "patch": 1})
        if req.headers.get("x-api-key") != KEY:
            raise web.HTTPUnauthorized()
        if path in self.denied:
            raise web.HTTPForbidden()
        if path == "/api/assets/statistics":
            return web.json_response({"images": 1200, "videos": 34, "total": 1234})
        if path == "/api/server/storage":
            return web.json_response({"diskUseRaw": 25, "diskSizeRaw": 100, "diskUsagePercentage": 25.0})
        if path == "/api/albums":
            if req.query.get("shared") and not self.old:
                raise web.HTTPBadRequest()
            return web.json_response([{"id": SHARED, "albumName": "Family"}] if req.query.get("shared") else [{"id": ALBUM, "albumName": "Holiday"}])
        if path == "/api/people":
            return web.json_response({"people": [{"id": PERSON, "name": "Ada"}, {"id": uid(903), "name": ""}]})
        if path == "/api/memories":
            assert req.query["for"] == date.today().isoformat()
            return web.json_response([{"assets": [photo(24)]}, {"assets": [photo(20), photo(21, type="VIDEO")]}])
        if path == "/api/search/random":
            assert body["visibility"] == "timeline"
            return web.json_response([photo(1), photo(2), photo(3, isTrashed=True), {"id": "../users"}])
        if path == "/api/search/metadata":
            if body.get("albumIds") == [ALBUM]:
                return web.json_response({"assets": {"items": [photo(5)]}})
            if "albumIds" in body:
                raise web.HTTPBadRequest()
            return web.json_response({"assets": {"items": [photo(6 if body.get("isFavorite") else 7 if body.get("personIds") == [PERSON] else 8)]}})
        if path.endswith("/thumbnail"):
            return web.Response(body=JPEG, content_type="image/jpeg")
        if path.startswith("/api/assets/") and req.method == ("PUT" if self.old else "PATCH"):
            self.puts.append((path.rsplit("/", 1)[1], body))
            return web.json_response({})
        raise web.HTTPNotFound()


class Host:
    def __init__(self):
        self.state, self.data, self.deck, self.settings, self.http = {}, Path(os.environ["DASHHUB_DATA"]), {}, {"port": 1}, None

    def set_state(self, key, value):
        self.state[key] = json.loads(json.dumps(value))

    def kick(self, *_):
        pass


def ask(role="admin", **query):
    req = SimpleNamespace(query=query)
    req.get = {"role": role}.get
    return req


async def raises(kind, call):
    try:
        await call
    except kind as e:
        return str(e)
    raise AssertionError(f"no {kind}")


def widgets(plugin, *found):
    plugin.deck_widgets = lambda *types: iter(found)


async def main():
    url = immich.server_url
    assert url("http://192.168.1.10:2283/") == url("http://192.168.1.10:2283/api") == "http://192.168.1.10:2283"
    assert url("https://photos.example.com") and url("http://nas.local:2283")
    assert not url("http://8.8.8.8:2283") and not url("ftp://nas") and not url("https://me:pw@example.com") and not url("nas:2283")

    fake = FakeImmich()
    app = web.Application()
    app.router.add_route("*", "/{path:.*}", fake.handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    host = Host()
    p = immich.Immich(host, HERE)
    p.t = lambda key, **values: key
    p.config = {"url": f"http://127.0.0.1:{port}", "key": ""}
    async with aiohttp.ClientSession() as host.http:
        everything = [{"type": "immich.frame", "source": s} for s in ("random", "favorites", "memories")] + [
            {"type": "immich.grid"}, {"type": "immich.grid", "source": "album", "album": ALBUM}, {"type": "immich.grid", "source": "album", "album": "holiday"},
            {"type": "immich.grid", "source": "album", "album": "Gone"}, {"type": "immich.grid", "source": "album"},
            {"type": "immich.grid", "source": "person", "person": "Ada"}]
        widgets(p, *everything)
        await p.start()
        await p.poll()
        assert host.state["immich"]["problem"] == "setup" and not fake.calls and p.status()[0] == "warn"

        p.config["key"] = "wrong"
        await p.configure()
        await p.poll()
        assert host.state["immich"]["problem"] == "auth" and p.status()[2] == "key"

        p.config["key"] = KEY
        await p.configure()
        await p.poll()
        state, photos = host.state["immich"], host.state["immich_photos"]
        assert state["connected"] and p.status() is None
        assert (state["photos"], state["videos"], state["disk"]) == (1200, 34, 0.25)
        ids = {s: [x["id"] for x in found] if found is not None else None for s, found in photos.items()}
        assert ids == {"random": [uid(1), uid(2)], "favorites": [uid(6)], "memories": [uid(24), uid(20)], "recent": [uid(8)], f"album:{ALBUM}": [uid(5)],
                       "album:holiday": [uid(5)], "album:Gone": None, "album:": None, "person:Ada": [uid(7)]}, ids
        assert photos["random"][0] == {"id": uid(1), "date": "2001-12-28", "fav": False, "place": "Lyon, France", "text": "Awalk"}

        before = len(fake.calls)
        await p.poll()
        assert len(fake.calls) == before, "nothing is read again before its time"

        ok = await p._photo(ask(id=uid(1), size="preview"))
        assert ok.body == JPEG and ok.content_type == "image/jpeg"
        await raises(web.HTTPNotFound, p._photo(ask(id=uid(500))))
        await raises(web.HTTPNotFound, p._photo(ask(id=uid(1), size="original")))

        await p.favorite(photo=uid(1), on=True)
        assert fake.puts == [(uid(1), {"isFavorite": True})] and host.state["immich_photos"]["random"][0]["fav"]
        fake.old = True
        await p.favorite(photo=uid(1), on=False)
        assert fake.puts[-1] == (uid(1), {"isFavorite": False}) and not host.state["immich_photos"]["random"][0]["fav"]
        assert await raises(RuntimeError, p.favorite(photo=uid(500))) == "immich.photo_not_found"
        fake.denied = {f"/api/assets/{uid(1)}"}
        assert await raises(RuntimeError, p.favorite(photo=uid(1))) == "immich.key_cannot_edit"

        names = lambda r: [o["label"] for o in json.loads(r.text)]
        assert names(await p._albums_route(ask())) == ["Family", "Holiday"]
        fake.old = False
        assert names(await p._albums_route(ask())) == ["Holiday"]
        assert names(await p._people_route(ask())) == ["Ada"]
        await raises(web.HTTPForbidden, p._people_route(ask(role="view")))

        for w in ({"type": "immich.frame"}, {"type": "immich.grid"}, {"type": "immich.library"}, {"type": "immich.grid", "source": "album", "album": "Gone"}):
            assert p.stream_deck(w, 2, 2)

        fake.down = True
        p.stats_at = None
        await p.poll()
        assert host.state["immich"]["problem"] == "server" and host.state["immich_photos"]["random"], "a cut keeps the photos on screen"
        fake.down = False
        fake.denied = {"/api/assets/statistics", "/api/server/storage"}
        await p.configure()
        await p.poll()
        assert host.state["immich"]["connected"] and host.state["immich"]["photos"] is None
        fake.denied = {"/api/search/random"}
        await p.configure()
        await p.poll()
        assert host.state["immich"]["problem"] == "forbidden"
    await runner.cleanup()

    texts = {lang: json.loads((HERE / f"locales/{lang}.json").read_text(encoding="utf-8")) for lang in ("en", "fr")}
    assert texts["en"].keys() == texts["fr"].keys()
    code = (HERE / "plugin.py").read_text(encoding="utf-8") + (HERE / "widget.js").read_text(encoding="utf-8")
    ids = {"immich.frame", "immich.grid", "immich.disk"}
    used = set(re.findall(r'"(immich\.[a-z_]+)"', code)) - ids
    assert used <= texts["en"].keys(), used - texts["en"].keys()


asyncio.run(main())
print("immich: ok")
