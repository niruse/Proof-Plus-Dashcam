/*
 * car-trips-card - the trips of a car with a dashcam, on one Home Assistant card.
 *
 * Totals for today / this week, kilometres per day, every trip with its top speed and
 * speeding, and the chosen trip on a map. One file, no dependencies; the map is Home
 * Assistant's own <ha-map>.
 *
 * Two integrations bring the same file and load it on every dashboard by themselves (there
 * is no resource to add): Proof Plus (proof_plus) and DDPAI Dashcam (ddpai). With both
 * installed the first one loaded draws both cars, so the two copies must stay identical.
 *
 *   type: custom:car-trips-card
 *   entity: sensor.<dashcam>_driven_this_week     # the only one that must be there
 *   title: My car
 *   lang: he | en | ru                            # default: the user's language
 *   ignition: binary_sensor.<car>_ignition        # these three are found by themselves on
 *   speed: sensor.<car>_speed                     # the same dashcam; set them to use others
 *   last_trip: sensor.<dashcam>_last_trip
 *   state: sensor.<dashcam>_state                 # "driving" counts as driving now too
 *
 * The route comes from the action <integration>.get_trip_route. When it is missing the map
 * shows where the trip began and ended, and says so.
 *
 * A trip may carry top_speed_measured and speed_known_min (minutes the speed was known).
 * Then a worked-out top speed is shown with "≈", and "no speeding" is said only when the
 * speed was known for most of the drive.
 */
(() => {
  const VERSION = "1.1.0";
  const TAG = "car-trips-card";
  const ROWS = 5;
  // Below this part of the drive with a known speed, "no speeding" would be a guess.
  const KNOWN_ENOUGH = 0.8;

  const T = {
    he: {
      dir: "rtl", locale: "he-IL", title: "נסיעות", today: "היום", week: "השבוע", km: 'ק"מ', kmh: 'קמ"ש',
      min: "דק'", hour: "ש'", trips: "נסיעות", time: "זמן נהיגה", top: "מהירות שיא", driving: "בנסיעה עכשיו",
      last: "נסיעה אחרונה", none: "אין נסיעות בזמן הזה", noData: "אין עדיין נתוני נסיעות",
      speeding: (n) => (n === 1 ? "חריגת מהירות אחת" : `${n} חריגות מהירות`), clean: "בלי חריגות מהירות",
      avg: "ממוצע", sec: "שנ'", over: (v, l) => `${v}, מותר ${l}`, overNo: (v) => `${v}, המגבלה לא ידועה`, road: (n) => `כביש ${n}`,
      more: (n) => (n === 1 ? "עוד נסיעה אחת" : `עוד ${n} נסיעות`), less: "פחות", start: "התחלה", end: "סיום", overLeg: "מעל המותר", route: "מסלול",
      loading: "טוען מסלול…", ends: "מוצגות רק נקודות ההתחלה והסיום", failed: "המסלול לא נטען. אפשר ללחוץ שוב על הנסיעה",
      fromHome: "מהבית", toHome: "לבית", perDay: 'ק"מ ליום', days: ["א'", "ב'", "ג'", "ד'", "ה'", "ו'", "ש'"],
      known: (p, l) => `המגבלה רשומה במפה ל-${p}% מהדרך. בשאר הכבישים הסף הוא ${l} קמ"ש.`, yesterday: "אתמול", overSet: (v, l) => `${v}, מעל ${l}`, above: (l) => `עבר את ${l} קמ"ש`, measured: (p, l) => `המהירות נקראה מהמצלמה ב-${p}% מזמן הנהיגה. הסימן ≈ הוא חישוב לפי המרחק והזמן. חריגה נספרת מעל ${l} קמ"ש.`,
    },
    en: {
      dir: "ltr", locale: "en-GB", title: "Trips", today: "Today", week: "This week", km: "km", kmh: "km/h",
      min: "min", hour: "h", trips: "Trips", time: "Driving time", top: "Top speed", driving: "Driving now",
      last: "Last trip", none: "No trips in this time", noData: "No trip data yet",
      speeding: (n) => (n === 1 ? "1 speeding stretch" : `${n} speeding stretches`), clean: "No speeding",
      avg: "average", sec: "s", over: (v, l) => `${v}, limit ${l}`, road: (n) => `road ${n}`, overNo: (v) => `${v}, the road's limit is not known`,
      more: (n) => (n === 1 ? "1 more trip" : `${n} more trips`), less: "Fewer", start: "Start", end: "End", overLeg: "Over the limit", route: "Route",
      loading: "Loading the route…", ends: "Only the start and the end are shown", failed: "The route did not load. Tap the trip again",
      fromHome: "from home", toHome: "to home", perDay: "km per day", days: ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"],
      known: (p, l) => `The map has the limit for ${p}% of the way. Elsewhere ${l} km/h counts.`, yesterday: "Yesterday", overSet: (v, l) => `${v}, above ${l}`, above: (l) => `Went above ${l} km/h`, measured: (p, l) => `The speed was read from the camera for ${p}% of the driving time. ≈ is worked out from distance and time. Speeding counts above ${l} km/h.`,
    },
    ru: {
      dir: "ltr", locale: "ru-RU", title: "Поездки", today: "Сегодня", week: "Неделя", km: "км", kmh: "км/ч",
      min: "мин", hour: "ч", trips: "Поездки", time: "В пути", top: "Макс. скорость", driving: "Сейчас едет",
      last: "Последняя поездка", none: "Нет поездок за это время", noData: "Данных о поездках пока нет",
      speeding: (n) => `Превышений скорости: ${n}`, clean: "Без превышений",
      avg: "средняя", sec: "с", over: (v, l) => `${v}, разрешено ${l}`, road: (n) => `дорога ${n}`, overNo: (v) => `${v}, ограничение неизвестно`,
      more: (n) => `Ещё поездок: ${n}`, less: "Меньше", start: "Начало", end: "Конец", overLeg: "Выше лимита", route: "Маршрут",
      loading: "Маршрут загружается…", ends: "Показаны только начало и конец", failed: "Маршрут не загрузился. Нажмите на поездку ещё раз",
      fromHome: "из дома", toHome: "домой", perDay: "км за день", days: ["Вс", "Пн", "Вт", "Ср", "Чт", "Пт", "Сб"],
      known: (p, l) => `Ограничение известно для ${p}% пути. На остальных дорогах порог ${l} км/ч.`, yesterday: "Вчера", overSet: (v, l) => `${v}, выше ${l}`, above: (l) => `Была скорость выше ${l} км/ч`, measured: (p, l) => `Скорость считана с камеры для ${p}% времени в пути. Знак ≈ означает расчёт по расстоянию и времени. Превышение считается выше ${l} км/ч.`,
    },
  };

  // --- pure helpers (car-trips-card.test.js) ---------------------------------------
  const esc = (v) =>
    String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const bdi = (v) => `<bdi>${esc(v)}</bdi>`;
  const good = (s) => !!s && !["unknown", "unavailable"].includes(s.state);
  const langOf = (want, hass) => {
    const l = String(want || hass?.language || "en").replace(/'/g, "").slice(0, 2);
    return T[l] ? l : "en";
  };
  // Trip times are ISO strings in the home's own time: read them as written.
  const dayOf = (iso) => String(iso).slice(0, 10);
  const clock = (iso) => String(iso).slice(11, 16);
  const addDays = (day, n) => new Date(Date.parse(`${day}T12:00:00Z`) + n * 864e5).toISOString().slice(0, 10);
  const weekday = (day) => new Date(`${day}T12:00:00Z`).getUTCDay();
  const todayIn = (tz, now = new Date()) => {
    try {
      return new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(now);
    } catch (e) {
      return now.toISOString().slice(0, 10);
    }
  };
  const meters = (a, b, c, d) => {
    const r = Math.PI / 180;
    const x = (d - b) * r * Math.cos(((a + c) / 2) * r);
    const y = (c - a) * r;
    return Math.hypot(x, y) * 6371000;
  };
  const sum = (trips) => ({
    trips: trips.length,
    km: Math.round(trips.reduce((n, t) => n + (t.distance_km || 0), 0) * 10) / 10,
    min: trips.reduce((n, t) => n + (t.duration_min || 0), 0),
    top: trips.reduce((n, t) => Math.max(n, t.top_speed || 0), 0),
    speeding: trips.reduce((n, t) => n + (t.speeding || 0), 0),
    known: trips.reduce((n, t) => n + (t.known_limit_km || 0), 0),
    ...speedKnown(trips),
  });
  /** How sure the speeds are. Trips without speed_known_min had their speed all the way. */
  const speedKnown = (trips) => {
    const top = trips.reduce((a, t) => (!a || (t.top_speed || 0) > (a.top_speed || 0) ? t : a), null);
    const min = trips.reduce((n, t) => n + (t.duration_min || 0), 0);
    const known = trips.reduce((n, t) => n + (t.speed_known_min ?? t.duration_min ?? 0), 0);
    return {
      partly: trips.some((t) => t.speed_known_min !== undefined),
      estimated: top?.top_speed_measured === false,
      part: min ? Math.min(1, known / min) : 0,
    };
  };
  const topText = (top, estimated, t) => (top ? `${estimated ? "≈" : ""}${top} ${t.kmh}` : "–");
  const duration = (min, t) =>
    min < 60 ? `${min} ${t.min}` : `${Math.floor(min / 60)}:${String(min % 60).padStart(2, "0")} ${t.hour}`;
  /** What to say about speeding, or null when too little of the speed is known to say it. */
  const flagOf = (s, limit, t) => {
    if (!s.trips) return null;
    if (s.speeding) return { bad: true, text: t.speeding(s.speeding) };
    if (s.partly && !s.estimated && limit && s.top > limit) return { bad: true, text: t.above(limit) };
    return s.part >= KNOWN_ENOUGH ? { bad: false, text: t.clean } : null;
  };
  /** The config with the dashcam's own last trip, ignition and speed where none were given. */
  const complete = (config, entities) => {
    const own = entities?.[config.entity];
    const found = {};
    for (const e of Object.values(entities || {})) {
      if (own?.device_id && e.device_id === own.device_id && e.platform === own.platform &&
        ["last_trip", "ignition", "speed", "state"].includes(e.translation_key)) found[e.translation_key] = e.entity_id;
    }
    return { ...found, ...config };
  };
  /** Sunday to Saturday of the week `today` is in. */
  const weekDays = (trips, today) => {
    const sunday = addDays(today, -weekday(today));
    return [0, 1, 2, 3, 4, 5, 6].map((i) => {
      const day = addDays(sunday, i);
      return { day, i, ...sum(trips.filter((x) => dayOf(x.start) === day)) };
    });
  };
  /** The route split where speeding begins and ends; neighbours share a point, so no hole shows. */
  const routeParts = (points) => {
    const parts = [];
    for (const p of points || []) {
      const over = !!p[4];
      const last = parts[parts.length - 1];
      if (!last || last.over !== over) parts.push({ over, points: last ? [last.points[last.points.length - 1], p] : [p] });
      else last.points.push(p);
    }
    return parts.filter((x) => x.points.length > 1);
  };

  const STYLE = `
    :host { display:block; --ct-bar:#2f7fd6; --ct-over:#d03b3b; --ct-start:#1f7a4f; --ct-end:#334155; }
    ha-card { border-radius:22px; overflow:hidden; box-shadow:0 6px 18px rgba(0,0,0,.18); }
    * { box-sizing:border-box; }
    button { font:inherit; color:inherit; background:none; border:0; padding:0; margin:0; cursor:pointer; text-align:inherit; }
    button:focus-visible { outline:3px solid var(--primary-color); outline-offset:2px; }
    .hero { color:#fff; background:linear-gradient(135deg,#1e293b,#334155); padding:18px; }
    .hero.live { background:linear-gradient(135deg,#1d4ed8,#2563eb); }
    .top { display:flex; align-items:center; justify-content:space-between; gap:10px; }
    .ttl { font-size:20px; font-weight:900; display:flex; align-items:center; gap:8px; }
    .seg { display:flex; background:rgba(255,255,255,.16); border-radius:999px; padding:3px; }
    .seg button { min-height:38px; padding:0 14px; border-radius:999px; font-size:13px; font-weight:700; color:#fff; }
    .seg button[aria-pressed=true] { background:#fff; color:#1e293b; }
    .live-row { margin-top:10px; font-size:14px; font-weight:700; display:flex; gap:8px; align-items:center; }
    .big { display:flex; align-items:baseline; gap:6px; margin-top:12px; }
    .big b { font-size:44px; font-weight:900; line-height:1; }
    .big span { font-size:15px; font-weight:700; opacity:.9; }
    .stats { display:grid; grid-template-columns:repeat(3,1fr); gap:8px; margin-top:14px; }
    .stat { background:rgba(255,255,255,.12); border-radius:14px; padding:9px 8px; min-width:0; }
    .stat small { display:block; font-size:12px; opacity:.88; }
    .stat b { display:block; font-size:16px; font-weight:800; margin-top:2px; white-space:nowrap; }
    .flag { display:inline-flex; align-items:center; gap:6px; margin-top:12px; border-radius:999px; padding:6px 12px; font-size:13px; font-weight:800; background:rgba(255,255,255,.16); }
    .flag.bad { background:#b3261e; }
    .flag ha-icon, .live-row ha-icon { --mdc-icon-size:17px; }
    .body { padding:14px 16px 16px; }
    .cap { font-size:12px; color:var(--secondary-text-color); margin-bottom:4px; }
    .days { display:grid; grid-template-columns:repeat(7,1fr); gap:2px; }
    .day { display:flex; flex-direction:column; align-items:center; justify-content:flex-end; height:112px; border-radius:12px; padding:4px 0; width:100%; }
    .day:hover:not(:disabled) { background:var(--secondary-background-color); }
    .day[aria-pressed=true] { background:var(--secondary-background-color); box-shadow:inset 0 0 0 2px var(--primary-text-color); }
    .day:disabled { cursor:default; }
    .day .v { font-size:12px; font-weight:700; color:var(--primary-text-color); height:17px; }
    .day .plot { flex:1; width:100%; display:flex; align-items:flex-end; justify-content:center; border-bottom:1px solid var(--divider-color); }
    .day i { width:22px; max-width:70%; background:var(--ct-bar); border-radius:4px 4px 0 0; }
    .day .n { font-size:12px; margin-top:4px; color:var(--secondary-text-color); display:flex; align-items:center; gap:2px; }
    .day.now .n { color:var(--primary-text-color); font-weight:800; }
    .day .n ha-icon { --mdc-icon-size:13px; color:var(--ct-over); }
    .mapbox { position:relative; margin-top:14px; height:250px; border-radius:16px; overflow:hidden; background:var(--secondary-background-color); }
    .mapbox ha-map { height:100%; width:100%; display:block; }
    .legend { display:flex; flex-wrap:wrap; gap:4px 14px; align-items:center; font-size:12px; color:var(--secondary-text-color); margin-top:8px; min-height:18px; }
    .legend span { display:inline-flex; align-items:center; gap:5px; }
    .dot { width:10px; height:10px; border-radius:50%; display:inline-block; }
    .line { width:16px; height:4px; border-radius:2px; display:inline-block; }
    .trips { margin-top:12px; display:flex; flex-direction:column; gap:8px; }
    .trip { width:100%; display:grid; grid-template-columns:1fr auto; gap:2px 10px; padding:11px 13px; border-radius:16px; background:var(--secondary-background-color); border:2px solid transparent; }
    .trip[aria-pressed=true] { border-color:var(--ct-bar); }
    .trip .when { font-weight:800; font-size:14px; color:var(--primary-text-color); }
    .trip .kms { font-weight:900; font-size:16px; color:var(--primary-text-color); white-space:nowrap; }
    .trip .sub { font-size:12.5px; color:var(--secondary-text-color); }
    .trip .max { font-size:12.5px; color:var(--secondary-text-color); white-space:nowrap; text-align:end; }
    .trip .bad { grid-column:1 / -1; margin-top:5px; font-size:12.5px; font-weight:700; color:var(--primary-text-color); display:flex; gap:6px; align-items:flex-start; }
    .trip .bad ha-icon { --mdc-icon-size:17px; color:var(--ct-over); flex:none; }
    .more { width:100%; text-align:center; min-height:44px; margin-top:6px; font-weight:800; font-size:13px; color:var(--primary-text-color); }
    .note { font-size:12px; color:var(--secondary-text-color); margin-top:8px; line-height:1.45; }
    .empty { padding:18px 4px; text-align:center; color:var(--secondary-text-color); font-size:14px; }
  `;

  // Node has no HTMLElement; the tests only use the helpers.
  class CarTripsCard extends (typeof HTMLElement === "undefined" ? Object : HTMLElement) {
    setConfig(config) {
      if (!config?.entity) throw new Error("car-trips-card: entity is missing (sensor.…_driven_this_week)");
      this._config = config;
      this._full = complete(config, this._hass?.entities);
      this._view = this._view || "week";
      this._routes = this._routes || new Map();
      this._key = "";
    }

    set hass(hass) {
      const first = !this._hass;
      this._hass = hass;
      if (!this._config) return;
      if (first || this._entities !== hass.entities) {
        this._entities = hass.entities;
        this._full = complete(this._config, hass.entities);
      }
      const c = this._full;
      const ids = [c.entity, c.last_trip, c.ignition, c.speed, c.state].filter(Boolean);
      const key = ids.map((i) => `${hass.states[i]?.state}|${hass.states[i]?.last_updated}`).join() +
        hass.language + todayIn(hass.config?.time_zone);
      if (!first && key === this._key) return;
      this._key = key;
      this._render();
    }

    getCardSize() { return 12; }
    getGridOptions() { return { columns: 12, min_columns: 6 }; }
    static getStubConfig(hass) {
      return { entity: Object.keys(hass?.states || {}).find((e) => Array.isArray(hass.states[e].attributes?.trip_list) && /_driven_this_week$/.test(e)) || "" };
    }

    static getConfigForm() {
      const pick = (domain, ...from) => ({ entity: { filter: from.length ? from.map((integration) => ({ domain, integration })) : { domain } } });
      const names = {
        entity: "Driven this week (the dashcam's sensor)", title: "Title", lang: "Language",
        ignition: "Ignition (empty: the dashcam's own)", speed: "Speed (empty: the dashcam's own)",
      };
      return {
        schema: [
          { name: "entity", required: true, selector: pick("sensor", "proof_plus", "ddpai") },
          { name: "title", selector: { text: {} } },
          { name: "lang", selector: { select: { mode: "dropdown", options: [{ value: "he", label: "עברית" }, { value: "en", label: "English" }, { value: "ru", label: "Русский" }] } } },
          { name: "ignition", selector: pick("binary_sensor") },
          { name: "speed", selector: pick("sensor") },
        ],
        computeLabel: (s) => names[s.name],
      };
    }

    get _t() { return T[langOf(this._config.lang, this._hass)]; }

    _trips() {
      const s = this._hass.states[this._config.entity];
      const list = [...(s?.attributes?.trip_list || [])];
      return list.sort((a, b) => Date.parse(b.start) - Date.parse(a.start));
    }

    _ensure() {
      if (this._root) return;
      this._root = this.attachShadow({ mode: "open" });
      this._root.innerHTML = `<style>${STYLE}</style><ha-card><div class="hero"></div><div class="body">
        <div class="chart"></div><div class="mapwrap" hidden><div class="mapbox"></div><div class="legend" aria-live="polite"></div></div>
        <div class="list"></div></div></ha-card>`;
      this._$ = (q) => this._root.querySelector(q);
      this._root.addEventListener("click", (ev) => this._click(ev));
    }

    _click(ev) {
      const b = ev.target.closest?.("button[data-do]");
      if (!b) return;
      const { do: what, v } = b.dataset;
      if (what === "view") { this._view = v; this._pick = null; this._all = false; }
      if (what === "day") { this._view = this._view === v ? "week" : v; this._pick = null; this._all = false; }
      if (what === "more") this._all = !this._all;
      if (what === "trip") {
        this._pick = v;
        if (this._routes.get(v) === "failed") this._routes.delete(v);
      }
      this._render();
      // The pressed button was drawn again: give the keyboard its place back.
      [...this._root.querySelectorAll("button[data-do]")].find((x) => x.dataset.do === what && x.dataset.v === v)?.focus({ preventScroll: true });
    }

    _render() {
      this._ensure();
      const h = this._hass, c = this._full, t = this._t;
      this._$("ha-card").dir = t.dir;
      const all = this._trips();
      const today = todayIn(h.config?.time_zone);
      const days = weekDays(all, today);
      const day = this._view === "today" ? today : this._view === "week" ? null : this._view;
      let shown = day ? all.filter((x) => dayOf(x.start) === day) : all;
      const s = sum(shown);
      const name = (d) => d === today ? t.today : d === addDays(today, -1) ? t.yesterday
        : new Date(`${d}T12:00:00Z`).toLocaleDateString(t.locale, { weekday: "long", day: "numeric", month: "numeric", timeZone: "UTC" });

      const driving = h.states[c.ignition]?.state === "on" || h.states[c.state]?.state === "driving";
      const speed = good(h.states[c.speed]) ? Math.round(parseFloat(h.states[c.speed].state)) : null;
      const limit = h.states[c.entity]?.attributes?.speed_limit;
      const flag = flagOf(s, limit, t);
      const seg = (v, label) => `<button data-do="view" data-v="${v}" aria-pressed="${this._view === v || (v === "today" && day === today)}">${esc(label)}</button>`;
      this._$(".hero").className = `hero${driving ? " live" : ""}`;
      this._$(".hero").innerHTML = `
        <div class="top"><div class="ttl"><ha-icon icon="mdi:map-marker-path"></ha-icon>${esc(c.title || t.title)}</div>
          <div class="seg">${seg("today", t.today)}${seg("week", t.week)}</div></div>
        ${driving ? `<div class="live-row"><ha-icon icon="mdi:car-speed-limiter"></ha-icon>${esc(t.driving)}${speed ? ` · ${bdi(`${speed} ${t.kmh}`)}` : ""}</div>` : ""}
        <div class="big"><b>${s.km}</b><span>${esc(t.km)} · ${esc(day ? name(day) : t.week)}</span></div>
        <div class="stats">
          <div class="stat"><small>${esc(t.trips)}</small><b>${s.trips}</b></div>
          <div class="stat"><small>${esc(t.time)}</small><b>${bdi(duration(s.min, t))}</b></div>
          <div class="stat"><small>${esc(t.top)}</small><b>${bdi(topText(s.top, s.estimated, t))}</b></div></div>
        ${flag ? `<div class="flag ${flag.bad ? "bad" : ""}"><ha-icon icon="mdi:${flag.bad ? "speedometer" : "check-circle"}"></ha-icon>${esc(flag.text)}</div>` : ""}`;

      const max = Math.max(...days.map((d) => d.km), 1);
      this._$(".chart").innerHTML = `<div class="cap">${esc(t.perDay)}</div><div class="days">${days.map((d) => {
        const label = `${name(d.day)}: ${d.km} ${t.km}, ${t.trips} ${d.trips}${d.speeding ? `, ${t.speeding(d.speeding)}` : ""}`;
        return `<button class="day${d.day === today ? " now" : ""}" data-do="day" data-v="${d.day}" aria-pressed="${day === d.day}" ${d.trips ? "" : "disabled"} title="${esc(label)}" aria-label="${esc(label)}">
          <span class="v">${d.trips ? Math.round(d.km) : ""}</span>
          <span class="plot">${d.trips ? `<i style="height:${Math.max(4, Math.round((d.km / max) * 100))}%"></i>` : ""}</span>
          <span class="n">${esc(t.days[d.i])}${d.speeding ? '<ha-icon icon="mdi:alert-circle"></ha-icon>' : ""}</span></button>`;
      }).join("")}</div>`;

      // A new week starts empty: the last trip is still worth showing.
      let heading = "";
      if (!all.length && c.last_trip && h.states[c.last_trip]?.attributes?.start) {
        shown = [h.states[c.last_trip].attributes];
        heading = `<div class="cap">${esc(t.last)}</div>`;
      }
      const picked = shown.find((x) => x.start === this._pick) || shown[0];
      const rows = this._all ? shown : shown.slice(0, ROWS);
      if (picked && !rows.includes(picked)) rows.push(picked);
      const pct = s.km ? Math.min(100, Math.round((s.known / s.km) * 100)) : 0;
      this._$(".list").innerHTML = !shown.length
        ? `<div class="empty">${esc(good(h.states[c.entity]) ? t.none : t.noData)}</div>`
        : `${heading}<div class="trips">${rows.map((x) => this._row(x, x === picked, name, t)).join("")}</div>
          ${shown.length > ROWS ? `<button class="more" data-do="more" data-v="" aria-expanded="${!!this._all}">${esc(this._all ? t.less : t.more(shown.length - ROWS))}</button>` : ""}
          ${s.km && limit ? `<div class="note">${esc(s.partly ? t.measured(s.part && Math.max(1, Math.round(s.part * 100)), limit) : t.known(pct, limit))}</div>` : ""}`;

      this._$(".mapwrap").hidden = !picked;
      if (picked) this._drawMap(picked);
    }

    _row(x, on, name, t) {
      const home = this._hass.states["zone.home"]?.attributes;
      const near = (lat, lng) => home && lat != null && meters(lat, lng, home.latitude, home.longitude) < Math.max(home.radius || 100, 150);
      const set = this._hass.states[this._config.entity]?.attributes?.speed_limit;
      const a = near(x.start_lat, x.start_lng), b = near(x.end_lat, x.end_lng);
      const place = a && !b ? ` · ${t.fromHome}` : b && !a ? ` · ${t.toHome}` : "";
      const bad = (x.speeding_list || []).map((o) => {
        const v = `${o.speed} ${t.kmh}`;
        return `<span class="bad"><ha-icon icon="mdi:alert-circle"></ha-icon><span>${esc(o.limit ? t.over(v, o.limit) : x.speed_known_min !== undefined && set ? t.overSet(v, set) : t.overNo(v))}${o.road ? ` · ${bdi(/^\d+$/.test(o.road) ? t.road(o.road) : o.road)}` : ""} · ${bdi(`${o.seconds} ${t.sec}`)} · ${bdi(clock(o.start))}</span></span>`;
      }).join("");
      return `<button class="trip" data-do="trip" data-v="${esc(x.start)}" aria-pressed="${on}">
        <span class="when">${esc(name(dayOf(x.start)))} ${bdi(`${clock(x.start)}–${clock(x.end)}`)}</span><span class="kms">${bdi(`${x.distance_km} ${t.km}`)}</span>
        <span class="sub">${bdi(duration(x.duration_min, t))} · ${esc(t.avg)} ${bdi(`${x.average_speed} ${t.kmh}`)}${esc(place)}</span>
        <span class="max">${esc(t.top)} ${bdi(topText(x.top_speed, x.top_speed_measured === false, t))}</span>${bad}</button>`;
    }

    async _loadMap() {
      if (this._map) return this._map;
      if (!customElements.get("ha-map")) {
        // Making a map card loads the element; the card itself is thrown away.
        const helpers = await window.loadCardHelpers?.();
        helpers?.createCardElement({ type: "map", entities: ["zone.home"] });
        await Promise.race([customElements.whenDefined("ha-map"), new Promise((r) => setTimeout(r, 15000))]);
        if (!customElements.get("ha-map")) return null;
      }
      if (!this._map) {
        this._map = document.createElement("ha-map");
        this._map.autoFit = true;
        this._map.fitPadding = 24;
        this._$(".mapbox").appendChild(this._map);
      }
      return this._map;
    }

    _route(trip) {
      const key = trip.start;
      const known = this._routes.get(key);
      if (known) return known;
      const h = this._hass;
      const { device_id: device, platform } = h.entities?.[this._config.entity] || {};
      if (!h.services?.[platform]?.get_trip_route || !device) return "ends";
      this._routes.set(key, "loading");
      h.callWS({
        type: "call_service", domain: platform, service: "get_trip_route",
        service_data: { device_id: device, start: key }, return_response: true,
      }).then((r) => {
        const points = r?.response?.points || [];
        this._routes.set(key, points.length > 1 ? points : "failed");
      }).catch(() => this._routes.set(key, "failed")).finally(() => {
        if (this._drawn?.trip.start === key) this._drawMap(this._drawn.trip);
      });
      return "loading";
    }

    async _drawMap(trip) {
      const t = this._t;
      const route = this._route(trip);
      this._drawn = { trip };
      const full = Array.isArray(route);
      const key = `${trip.start}|${full ? "full" : "ends"}`;
      const css = getComputedStyle(this);
      const col = (n, d) => css.getPropertyValue(n).trim() || d;
      const bar = col("--ct-bar", "#2f7fd6"), over = col("--ct-over", "#d03b3b");
      const a = col("--ct-start", "#1f7a4f"), b = col("--ct-end", "#334155");
      const line = (c, text) => `<span><i class="line" style="background:${c}"></i>${esc(text)}</span>`;
      const dot = (c, text) => `<span><i class="dot" style="background:${c}"></i>${esc(text)}</span>`;
      this._$(".legend").innerHTML = dot(a, `${t.start} ${clock(trip.start)}`) + dot(b, `${t.end} ${clock(trip.end)}`) +
        (full ? line(bar, t.route) + (route.some((p) => p[4]) ? line(over, t.overLeg) : "") : `<span>${esc({ loading: t.loading, failed: t.failed, ends: t.ends }[route])}</span>`);
      const map = await this._loadMap();
      if (!map || this._drawn.trip !== trip || this._mapKey === key) return;
      this._mapKey = key;
      map.hass = this._hass;
      const at = (lat, lng, stamp) => ({ point: [lat, lng], timestamp: new Date(stamp) });
      const paths = full
        ? routeParts(route).map((p) => ({ color: p.over ? over : bar, gradualOpacity: 0, points: p.points.map((x) => at(x[1], x[2], x[0] * 1000)) }))
        : [];
      paths.push({ color: a, points: [at(trip.start_lat, trip.start_lng, trip.start)] });
      paths.push({ color: b, points: [at(trip.end_lat, trip.end_lng, trip.end)] });
      map.paths = paths;
      await map.updateComplete;
      const all = paths.flatMap((p) => p.points.map((x) => x.point));
      const fit = () => { if (this._mapKey === key) map.fitBounds ? map.fitBounds(all, { pad: 0.15 }) : map.fitMap?.(); };
      setTimeout(fit, 250);
    }
  }

  const lib = { VERSION, T, langOf, dayOf, clock, addDays, weekday, todayIn, meters, sum, duration, weekDays, routeParts, complete, flagOf, topText, esc };
  if (typeof module !== "undefined" && module.exports) { module.exports = lib; return; }
  CarTripsCard.lib = lib;
  if (!customElements.get(TAG)) customElements.define(TAG, CarTripsCard);
  window.customCards = window.customCards || [];
  if (!window.customCards.some((c) => c.type === TAG)) {
    window.customCards.push({ type: TAG, name: "Car Trips", description: "Trips, speed and routes from a Proof Plus or DDPAI dashcam.", preview: true,
      documentationURL: "https://github.com/niruse/Proof-Plus-Dashcam#the-trips-card" });
  }
})();
