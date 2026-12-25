// Pi screen, 480x320: countdown, toasts, swipes, menu, dimming. Keeps redraws to a minimum.
const $ = (s, el = document) => el.querySelector(s);
const SIDE = 70, UP = 80, TAP = 12;  // resistive touch is noisy, so these are large
const DIM_AFTER = Number(document.body.dataset.dim) * 60000;
let toastTimer, dimTimer, finger = null, ignoreUntil = 0, waking = false, newest = Number($("#kiosk").dataset.newestId);

function toast(text) {
  const box = $("#toast");
  box.textContent = text;
  box.classList.add("on");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.classList.remove("on"), 3500);
}
const GOOD = ["SENT TO PHONE", "NEW DRAFT READY", "CLIENT CONTACTED"], PLAIN = ["SKIPPED", "SCANNING..."];
document.body.addEventListener("toast", e => {
  const text = e.detail.value;
  toast(text);
  if (!PLAIN.includes(text)) play(GOOD.includes(text) ? "good" : "bad");
});
// The sound of the press itself. The result has its own sound, above.
document.body.addEventListener("click", e => {
  const pressed = e.target.closest("button, [data-drop], #full, .card .dm[data-full]");
  if (pressed) play(pressed.dataset.sfx ?? "tap");
});

function tick() {
  for (const el of document.querySelectorAll("[data-next]")) {
    const left = Math.max(0, Math.ceil((el.dataset.next - Date.now() / 1000) / 60));
    const text = [left / 60, left % 60].map(n => String(Math.floor(n)).padStart(2, "0")).join(":");
    if (el.textContent !== text) el.textContent = text;
  }
}

// Drops extra tags, last first, until the row fits.
function fitTags() {
  const row = $(".row");
  for (const tag of row ? [...row.querySelectorAll(".extra")].reverse() : []) {
    if (row.scrollWidth <= row.clientWidth) break;
    tag.remove();
  }
}

// Dimming, off when dim_after_minutes is 0. The first touch on a dark screen only wakes it, and the
// touches just after are dropped too, because a resistive screen can report one press as several.
function wake() {
  $("#dim").hidden = true;
  clearTimeout(dimTimer);
  if (DIM_AFTER) dimTimer = setTimeout(() => { $("#dim").hidden = false; }, DIM_AFTER);
}
addEventListener("pointerdown", e => {
  waking = !$("#dim").hidden;
  if (waking) ignoreUntil = Date.now() + 700;
  if (Date.now() < ignoreUntil) e.stopPropagation();
  wake();
}, true);
addEventListener("click", e => {
  if (waking || Date.now() < ignoreUntil) { e.stopPropagation(); e.preventDefault(); }
}, true);

const show = (id) => htmx.ajax("GET", `/partials/kiosk?id=${id}`, { target: "#kiosk", swap: "outerHTML" });
function step(direction) {
  const { nextGig, previous } = $("#kiosk").dataset;
  const id = Number(direction > 0 ? nextGig : previous);
  if (id) show(id);
  return id;
}

// The popup for a new gig closes itself when its own animation ends. A tap opens the gig.
document.body.addEventListener("animationend", e => {
  if (e.target.matches("[data-drop]")) e.target.remove();
});

document.body.addEventListener("click", e => {
  const drop = e.target.closest("[data-drop]");
  if (drop) {
    ignoreUntil = Date.now() + 500;
    crateSound?.disconnect();
    show(drop.dataset.drop);
    return void drop.remove();
  }
  if (e.target.closest("#full")) return void ($("#full").hidden = true);
  if (e.target.closest("[data-step]")) return step(1);
  if (e.target.closest("[data-close]")) return void setTimeout(() => $("#menu").replaceChildren());
  if (e.target.closest(".card .dm, .card .t") && $(".card .dm[data-full]")) {
    $("#full").textContent = `[ TAP TO CLOSE ]\n\n${$(".card .t").textContent}\n\n${$(".card .dm").textContent}`;
    $("#full").hidden = false;
  }
});

// Left and right change the gig, up skips it.
document.body.addEventListener("pointerdown", e => {
  if (e.isPrimary && Date.now() > ignoreUntil && e.target.closest(".card:not(.empty)")) {
    finger = { x: e.clientX, y: e.clientY };
  }
});
for (const end of ["pointerup", "pointercancel"]) addEventListener(end, e => {
  if (!finger || !e.isPrimary) return;
  const dx = e.clientX - finger.x, dy = e.clientY - finger.y, across = Math.abs(dx), along = Math.abs(dy);
  finger = null;
  if (Math.hypot(dx, dy) < TAP || e.type === "pointercancel") return;
  ignoreUntil = Date.now() + 400;  // also swallows the click that follows
  if ($(".btn:disabled")) return;
  if (across > SIDE && across > 2 * along) step(dx < 0 ? 1 : -1) && play("tap");
  else if (dy < -UP && along > 2 * across) {
    play("skip");
    htmx.ajax("POST", `/gigs/${$("#kiosk").dataset.id}/skip`,
              { source: "#kiosk", swap: "none", values: { reason: "swiped" } });
  }
});

document.body.addEventListener("htmx:beforeRequest", e => {
  const { elt, requestConfig } = e.detail;
  if (elt.dataset.busy) elt.textContent = elt.dataset.busy;
  const poll = elt.id === "kiosk" && requestConfig.path.startsWith("/partials/")
    && requestConfig.triggeringEvent?.type !== "refresh";
  if (poll && (finger || $(".btn:disabled"))) e.preventDefault();
});
document.body.addEventListener("htmx:afterRequest", e => {
  const { elt, failed, successful } = e.detail;
  if (elt.dataset?.busy && elt.isConnected) {
    elt.textContent = elt.classList.contains("b2") ? "REDO" : "SEND TO PHONE";
  }
  if (failed && !successful && elt.id !== "kiosk") {
    toast("SOMETHING WENT WRONG");
    play("bad");
  }
});
document.body.addEventListener("htmx:sendError", () => toast("GIGBOT IS RESTARTING"));
document.body.addEventListener("htmx:afterSwap", e => {
  const drop = e.detail.target.id === "drop" && $("[data-drop]");
  if (drop && drop.dataset.quiet !== "1") play("crate", Number(drop.dataset.tier));
  tick();
  fitTags();
  const id = Number($("#kiosk").dataset.newestId);
  if (id > newest) {
    htmx.ajax("GET", `/kiosk/drop?after=${newest}`, { target: "#drop", swap: "innerHTML" });
    newest = id;
    wake();
  }
});
document.body.addEventListener("contextmenu", e => e.preventDefault());

tick();
document.fonts.ready.then(fitTags);
setInterval(tick, 5000);
wake();
