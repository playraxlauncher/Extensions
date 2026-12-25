// In a call's own page: who is speaking, for the ring around their face in Playrax. It looks at what the page shows, and changes nothing.
(() => {
    if (!location.pathname.includes("/call/")) return;
    const to = location.href.split("/call/")[0] + "/said";
    let last = "";
    setInterval(() => {
        const now = [...document.querySelectorAll('[class*="_speaking_"]')].map((tile) => tile.querySelector('[data-testid="name_tag"]')?.textContent ?? "").filter(Boolean);
        const words = JSON.stringify([...new Set(now)].sort());
        if (words === last) return;
        last = words;
        fetch(to, { method: "POST", body: `{"what":"speaking","names":${words}}` }).catch(() => {});
    }, 200);
})();
