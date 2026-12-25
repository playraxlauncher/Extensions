// In a call's own page: who is speaking, for the ring around their face in Playrax. Only how loud each of them is is looked at. Nothing of
// what is said is kept or goes anywhere, and nothing in the page is changed. It needs no picture, so it works out of sight as well.
(() => {
    if (!location.pathname.includes("/call/")) return;
    const to = location.href.split("/call/")[0] + "/said", LOUD = 0.01, STAYS = 450;
    const lines = new Set(), whose = new Map(), called = new Map();        // the connections, whose each sound is, and what they are called

    const Line = window.RTCPeerConnection;
    window.RTCPeerConnection = class extends Line {
        constructor(...about) {
            super(...about);
            lines.add(this);
            this.addEventListener("track", ({ track, streams }) => {
                const id = /PA_\w+/.exec(streams[0]?.id ?? "")?.[0];
                if (track.kind === "audio" && id) whose.set(track.id, id);
            });
        }
    };
    // LiveKit says who is there in messages of its own kind. In them a "PA_…" is followed by what that one is called.
    const words = new TextDecoder();
    const learn = (data) => {
        const all = new Uint8Array(data);
        for (let i = 2; i + 3 < all.length; i++) {
            if (all[i] !== 80 || all[i + 1] !== 65 || all[i + 2] !== 95 || all[i - 2] !== 10) continue;
            const end = i + all[i - 1], long = all[end + 1];
            if (all[end] === 18 && long > 0 && long < 128 && end + 2 + long <= all.length) called.set(words.decode(all.subarray(i, end)), words.decode(all.subarray(end + 2, end + 2 + long)));
        }
    };
    const Wire = window.WebSocket;
    window.WebSocket = class extends Wire {
        constructor(...about) {
            super(...about);
            this.addEventListener("message", ({ data }) => (data instanceof ArrayBuffer ? learn(data) : data instanceof Blob ? data.arrayBuffer().then(learn) : null));
        }
    };

    const heard = new Map(), before = new Map();
    let last = "";
    const loud = (about, key) => {       // how loud something has been since it was asked about the last time
        const [energy, long] = before.get(key) ?? [about.totalAudioEnergy, about.totalSamplesDuration], passed = about.totalSamplesDuration - long;
        before.set(key, [about.totalAudioEnergy, about.totalSamplesDuration]);
        return passed > 0 && Math.sqrt((about.totalAudioEnergy - energy) / passed) > LOUD;
    };
    setInterval(async () => {
        const now = Date.now();
        for (const line of lines) {
            if (line.connectionState === "closed") lines.delete(line);
            if (line.connectionState !== "connected") continue;
            for (const about of (await line.getStats().catch(() => new Map())).values()) {
                if (about.kind !== "audio" || about.totalAudioEnergy === undefined || !loud(about, about.type + about.id)) continue;
                if (about.type === "media-source") heard.set("", now);
                else if (about.type === "inbound-rtp") heard.set(called.get(whose.get(about.trackIdentifier)) ?? "?", now);
            }
        }
        const some = [...heard].filter(([, at]) => now - at < STAYS).map(([who]) => who).sort(), said = JSON.stringify({ what: "speaking", who: some });
        if (said === last) return;
        last = said;
        fetch(to, { method: "POST", body: said }).catch(() => {});
    }, 200);
})();
