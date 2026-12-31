// In a call's own page: its buttons are Playrax's, under the picture. The ones that are here are only put out of sight, for Playrax presses
// them when one of its own is pressed: sharing a screen, a raised hand and the settings have no other way in.
(() => {
    if (!location.pathname.includes("/call/")) return;
    const to = location.href.split("/call/")[0] + "/said", find = (name) => document.querySelector(`[data-testid="${name}"]`);
    const look = document.createElement("style");
    look.textContent = `[data-testid="footer-container"] { position: absolute !important; height: 0 !important; min-height: 0 !important; padding: 0 !important; opacity: 0 !important; overflow: hidden !important; pointer-events: none !important; }
[data-playrax-full] { position: fixed !important; inset: 0 !important; width: 100vw !important; height: 100vh !important; max-width: none !important; max-height: none !important; margin: 0 !important; transform: none !important; z-index: 2147483000 !important; background: var(--cpd-color-bg-canvas-default, #000); }`;
    const parts = {
        screen: () => find("incall_screenshare"),
        settings: () => find("settings-bottom-left") ?? find("settings-bottom-center") ?? find("settings-app-bar"),
        hand: () => document.querySelector('[data-testid="footer-container"] [class*="raiseHand"]'),
    };
    window.playraxCall = (what) => (what === "leave_full" ? void document.exitFullscreen() : Boolean(parts[what]?.()?.click() ?? parts[what]?.()));
    // The colours Playrax has, over the call's own. Said from outside, and again whenever they change.
    const colours = document.createElement("style");
    window.playraxLook = (css) => {
        colours.textContent = css;
        if (!colours.isConnected) document.head?.append(colours);
        return true;
    };
    // Full screen is Playrax's to do. The browser's own took the measure of the wrong screen, and what was to be seen lay
    // half outside it. So what asks for it fills the page instead, and Playrax is told to fill the screen with the page.
    let held = null;
    const full = (on) => fetch(to, { method: "POST", body: JSON.stringify({ what: "full", on }) }).catch(() => {});
    const leave = () => {
        if (held) {
            held.removeAttribute("data-playrax-full");
            held = null;
            document.dispatchEvent(new Event("fullscreenchange"));
            full(false);
        }
        return Promise.resolve();
    };
    Element.prototype.requestFullscreen = function () {
        if (held !== this) {
            held?.removeAttribute("data-playrax-full");
            held = this;
            this.setAttribute("data-playrax-full", "");
            document.dispatchEvent(new Event("fullscreenchange"));
            full(true);
        }
        return Promise.resolve();
    };
    Document.prototype.exitFullscreen = leave;
    Object.defineProperty(Document.prototype, "fullscreenElement", { configurable: true, get: () => (held?.isConnected ? held : null) });
    let last = "";
    setInterval(() => {
        if (!look.isConnected) document.head?.append(look);
        const said = JSON.stringify({ what: "hands", sharing: parts.screen()?.getAttribute("aria-checked") === "true", some: Object.keys(parts).filter((name) => parts[name]()) });
        if (said === last) return;
        last = said;
        fetch(to, { method: "POST", body: said }).catch(() => (last = ""));
    }, 300);
})();
