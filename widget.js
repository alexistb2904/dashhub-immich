const { html, hooks, live: state = window.DashHub.state, registerWidget, run, Icon, Empty, Bar, openSheet, useCoverGrid, t, locale, now, editing } = window.DashHub;
const { useState, useEffect } = hooks;

const src = (photo, size) => `/p/immich/photo?id=${photo.id}&size=${size}`;

function sourceOf(w) {
  const source = w.source || (w.type === "immich.grid" ? "recent" : "random");
  return source === "album" || source === "person" ? `${source}:${String(w[source] ?? "").trim()}` : source;
}

const when = (photo) => {
  const day = new Date(`${photo.date}T12:00`);
  return isNaN(day) ? "" : day.toLocaleDateString(locale(), { day: "numeric", month: "long", year: "numeric" });
};
const yearsAgo = (photo) => new Date().getFullYear() - Number(photo.date.slice(0, 4));

function ago(photo) {
  const n = yearsAgo(photo);
  return n === 1 ? t("immich.one_year_ago") : t("immich.n_years_ago", { n });
}

function photosOf(w) {
  const s = state.value.immich;
  const source = sourceOf(w);
  const photos = state.value.immich_photos?.[source];
  if (photos?.length) return { photos };
  if (!s) return { empty: html`<${Empty} icon="image" title=${t("immich.is_off")} hint=${t("immich.turn_it_on")} />` };
  if (!s.connected) return { empty: html`<${Empty} icon="image" title=${t("immich.not_connected")} hint=${t(`immich.problem_${s.problem}`)} />` };
  if (photos === undefined) return { empty: html`<${Empty} icon="image" title=${t("immich.loading")} />` };
  if (photos === null) {
    const [kind, chosen] = source.split(":");
    return { empty: html`<${Empty} icon=${kind === "person" ? "user" : "album"} title=${t(`immich.${chosen ? "missing" : "pick"}_${kind}`)} />` };
  }
  return { empty: html`<${Empty} icon="image" title=${t(source === "memories" ? "immich.no_memories" : "immich.no_photos")} />` };
}

function Heart({ w, photo }) {
  return html`
    <button class=${`immich-heart${photo.fav ? " on" : ""}`} aria-label=${t("immich.favorite")} aria-pressed=${photo.fav}
      onClick=${() => !editing.value && run(w, "immich.favorite", { photo: photo.id, on: !photo.fav })}>
      <${Icon} name=${photo.fav ? "heart-fill" : "heart"} size=${22} />
    </button>`;
}

function Caption({ w, photo }) {
  const main = sourceOf(w) === "memories" ? ago(photo) : when(photo);
  return html`
    <span class="immich-caption">
      ${main && html`<b>${main}</b>`}
      ${photo.place && html`<span>${photo.place}</span>`}
    </span>`;
}

function Viewer({ w, id }) {
  const { photos, empty } = photosOf(w);
  const [at, setAt] = useState(id);
  if (empty) return html`<div class="sheet-body">${empty}</div>`;
  const i = Math.max(0, photos.findIndex((p) => p.id === at));
  const photo = photos[i];
  const go = (by) => setAt(photos[(i + by + photos.length) % photos.length].id);
  return html`
    <div class="immich-viewer">
      <img key=${`${photo.id}-small`} src=${src(photo, "thumbnail")} alt="" />
      <img key=${photo.id} src=${src(photo, "preview")} alt=${photo.text || when(photo)} />
      ${photos.length > 1 && html`
        <button class="immich-turn" aria-label=${t("immich.previous")} onClick=${() => go(-1)}><${Icon} name="chevron-left" size=${32} /></button>
        <button class="immich-turn next" aria-label=${t("immich.next")} onClick=${() => go(1)}><${Icon} name="chevron-right" size=${32} /></button>`}
      <div class="immich-foot">
        <span class="immich-caption">
          <b>${[when(photo), photo.place].filter(Boolean).join(" · ")}</b>
          ${photo.text && html`<span>${photo.text}</span>`}
        </span>
        <${Heart} w=${w} photo=${photo} />
      </div>
    </div>`;
}

const open = (w, photo) => !editing.value && openSheet(Viewer, { w, id: photo.id });

function Frame({ w }) {
  const { photos, empty } = photosOf(w);
  const [, tick] = useState(0);
  const [shown, setShown] = useState([]);
  const every = Math.max(5, Number(w.every) || 20);
  // The order comes from the random ids and the turn from the clock, so every screen shows the same photo at the same time.
  const order = photos && (w.shuffle === false ? photos : [...photos].sort((a, b) => (a.id < b.id ? -1 : 1)));
  const next = order?.[Math.floor(now() / every) % order.length];

  useEffect(() => {
    const wait = setTimeout(() => tick((n) => n + 1), (every - (now() % every)) * 1000 + 50);
    return () => clearTimeout(wait);
  });
  useEffect(() => {
    if (!next) return;
    const img = new Image();
    img.onload = () => setShown((old) => (old.at(-1)?.id === next.id ? old : [...old.slice(-1), next]));
    img.src = src(next, "preview");
    return () => { img.onload = null; };
  }, [next?.id]);

  if (empty) return empty;
  const last = shown.at(-1);
  if (!last) return null;
  const photo = photos.find((p) => p.id === last.id) ?? last;
  return html`
    <div class=${`immich-frame${w.fit === "contain" ? " whole" : ""}`}>
      <button class="immich-open" aria-label=${[t("immich.open_photo"), when(photo)].filter(Boolean).join(", ")} onClick=${() => open(w, photo)}>
        ${shown.map((p) => html`<img key=${p.id} src=${src(p, "preview")} alt="" />`)}
      </button>
      ${w.caption !== false && html`<${Caption} w=${w} photo=${photo} />`}
      ${w.heart !== false && html`<${Heart} w=${w} photo=${photo} />`}
    </div>`;
}

function Cells({ w, photos }) {
  const [ref, style] = useCoverGrid(photos.length, { min: 84, ideal: 120 });
  const memories = sourceOf(w) === "memories";
  return html`
    <div class="immich-grid" ref=${ref} style=${style}>
      ${photos.map((p) => html`
        <button key=${p.id} class="immich-cell" aria-label=${[t("immich.open_photo"), when(p)].filter(Boolean).join(", ")} onClick=${() => open(w, p)}>
          <img src=${src(p, "thumbnail")} alt="" loading="lazy" decoding="async" />
          ${memories && html`<span>${p.date.slice(0, 4)}</span>`}
          ${p.fav && !memories && html`<${Icon} name="heart-fill" size=${14} />`}
        </button>`)}
    </div>`;
}

function Grid({ w }) {
  const { photos, empty } = photosOf(w);
  return empty ?? html`<${Cells} w=${w} photos=${photos} />`;
}

function bytes(n) {
  const unit = n >= 1024 ** 4 ? ["terabyte", 4] : ["gigabyte", 3];
  return (n / 1024 ** unit[1]).toLocaleString(locale(), { style: "unit", unit: unit[0], maximumFractionDigits: n >= 100 * 1024 ** unit[1] ? 0 : 1 });
}

function Library() {
  const s = state.value.immich;
  if (!s?.connected && s?.photos == null) return photosOf({ type: "immich.library", source: "library" }).empty;
  return html`
    <div class="immich-library">
      ${s.photos != null && html`
        <div class="immich-counts">
          ${[["photos", s.photos], ["videos", s.videos]].map(([key, n]) => html`
            <span key=${key}><b data-fit>${n.toLocaleString(locale())}</b><small>${t(`immich.${key}`)}</small></span>`)}
        </div>`}
      ${s.disk != null && html`
        <${Bar} label=${t("immich.storage")} text=${t("immich.used_of", { used: bytes(s.disk_used), size: bytes(s.disk_size) })}
          short=${bytes(s.disk_used)} ratio=${s.disk} alert=${0.9} />`}
      ${s.photos == null && s.disk == null && html`<${Empty} icon="image" title=${t("immich.key_cannot_count")} />`}
    </div>`;
}

registerWidget("immich.frame", Frame);
registerWidget("immich.grid", Grid);
registerWidget("immich.library", Library);
