// Phone and desktop layout: countdown, toasts, swipe to skip, long press to edit, copy and open.
const $ = (s, el = document) => el.querySelector(s);
let toastTimer, finger = null, suppressClick = false, scrollTop = 0;

function toast(text) {
  const box = $("#toast");
  box.textContent = text;
  box.classList.add("on");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.classList.remove("on"), 3500);
}
document.body.addEventListener("toast", e => toast(e.detail.value));

function tick() {
  for (const el of document.querySelectorAll("[data-next]")) {
    const left = Math.max(0, el.dataset.next - Math.floor(Date.now() / 1000));
    el.textContent = [left / 3600, left / 60 % 60, left % 60].map(n => String(Math.floor(n)).padStart(2, "0")).join(":");
  }
}
tick();
setInterval(tick, 1000);

// The 30 second poll waits while someone is typing, choosing a skip reason, touching or waiting.
document.body.addEventListener("htmx:beforeRequest", e => {
  const { elt, requestConfig } = e.detail;
  if (elt.id === "board") {
    const asked = requestConfig.triggeringEvent?.type === "refresh";
    if (!asked && (finger || $(".edit, .reason, .btn:disabled"))) e.preventDefault();
  } else if (elt.dataset.busy) {
    elt.dataset.label = elt.textContent;
    elt.textContent = elt.dataset.busy;
  }
});
document.body.addEventListener("htmx:afterRequest", e => {
  const { elt } = e.detail;
  if (elt.dataset?.label) elt.textContent = elt.dataset.label;
  if (elt.id !== "board" && e.detail.failed) toast("SOMETHING WENT WRONG");
});
document.body.addEventListener("htmx:sendError", () => toast("GIGBOT IS NOT REACHABLE"));
document.body.addEventListener("htmx:beforeSwap", () => { scrollTop = $(".list")?.scrollTop ?? 0; });
document.body.addEventListener("htmx:afterSwap", e => {
  if ($(".list")) $(".list").scrollTop = scrollTop;
  tick();
  e.detail.elt.querySelector?.("[autofocus]")?.focus();
});

// Copy must finish inside the tap, before the new tab opens. navigator.clipboard is missing on
// plain http from a phone, so the old execCommand way does the work there.
function copy(text) {
  if (window.isSecureContext && navigator.clipboard) {
    navigator.clipboard.writeText(text).catch(() => toast("COPY FAILED"));
    return true;
  }
  const area = document.createElement("textarea");
  area.value = text;
  area.readOnly = true;
  area.style.cssText = "position:fixed;top:0;left:0;opacity:0;font-size:16px";
  document.body.append(area);
  area.select();
  area.setSelectionRange(0, text.length);
  const ok = document.execCommand("copy");
  area.remove();
  return ok;
}

document.body.addEventListener("click", e => {
  const button = e.target.closest("[data-open]");
  if (!button) return;
  const { copy: text, open, id } = button.dataset;
  if (text === "") return toast("NO DRAFT YET. TAP REDO.");
  if (text && !copy(text)) {
    getSelection().selectAllChildren($(`#card-${id} .dm`));
    return toast("LONG PRESS THE TEXT TO COPY IT");
  }
  window.open(open, "_blank", "noopener");
  htmx.ajax("POST", `/gigs/${id}/opened`, { source: button, swap: "none" });
});

// Swipe left to skip. Long press the message to edit it.
document.body.addEventListener("pointerdown", e => {
  if (!e.isPrimary || e.target.closest("button, textarea, input")) return;
  const card = e.target.closest(".card[data-swipe]");
  if (!card) return;
  finger = { card, x: e.clientX, y: e.clientY, moved: false };
  const message = e.target.closest("[data-edit]");
  if (message && e.pointerType !== "mouse") {
    finger.press = setTimeout(() => {
      finger = null;
      suppressClick = true;
      htmx.ajax("GET", message.dataset.edit, { target: message, swap: "outerHTML" });
    }, 600);
  }
});
addEventListener("pointermove", e => {
  if (!finger || !e.isPrimary) return;
  const dx = e.clientX - finger.x, dy = e.clientY - finger.y;
  if (Math.hypot(dx, dy) > 10) {
    finger.moved = true;
    clearTimeout(finger.press);
  }
  const sideways = dx < 0 && -dx > 2 * Math.abs(dy);
  finger.card.style.transform = finger.moved && sideways ? `translateX(${dx}px)` : "";
  finger.skip = sideways && dx < -100;
});
for (const end of ["pointerup", "pointercancel"]) addEventListener(end, e => {
  if (!finger || !e.isPrimary) return;
  const { card, skip, moved, press } = finger;
  finger = null;
  clearTimeout(press);
  suppressClick = moved;
  card.style.transform = "";
  if (skip && e.type === "pointerup") {
    htmx.ajax("POST", `/gigs/${card.dataset.id}/skip`, { source: card, swap: "none", values: { reason: "swiped" } });
  }
});
addEventListener("click", e => {  // the click that follows a swipe or long press is not a tap
  if (suppressClick) { e.stopPropagation(); e.preventDefault(); }
  suppressClick = false;
}, true);
document.body.addEventListener("contextmenu", e => {
  if (e.target.closest("[data-edit]") && e.pointerType !== "mouse") e.preventDefault();
});
