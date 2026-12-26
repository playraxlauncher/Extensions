// In a call's own page: its buttons are Playrax's, under the picture. The ones that are here are only put out of sight, for Playrax presses
// them when one of its own is pressed: sharing a screen, a raised hand and the settings have no other way in.
(() => {
    if (!location.pathname.includes("/call/")) return;
    const to = location.href.split("/call/")[0] + "/said", find = (name) => document.querySelector(`[data-testid="${name}"]`);
    const look = document.createElement("style");
    look.textContent = `[data-testid="footer-container"] { position: absolute !important; height: 0 !important; min-height: 0 !important; padding: 0 !important; opacity: 0 !important; overflow: hidden !important; pointer-events: none !important; }`;
    const parts = {
        screen: () => find("incall_screenshare"),
        settings: () => find("settings-bottom-left") ?? find("settings-bottom-center") ?? find("settings-app-bar"),
        hand: () => document.querySelector('[data-testid="footer-container"] [class*="raiseHand"]'),
    };
    window.playraxCall = (what) => Boolean(parts[what]?.()?.click() ?? parts[what]?.());
    let last = "";
    setInterval(() => {
        if (!look.isConnected) document.head?.append(look);
        const said = JSON.stringify({ what: "hands", sharing: parts.screen()?.getAttribute("aria-checked") === "true", some: Object.keys(parts).filter((name) => parts[name]()) });
        if (said === last) return;
        last = said;
        fetch(to, { method: "POST", body: said }).catch(() => (last = ""));
    }, 300);
})();
