// How this page and Playrax talk. What Playrax wants comes in through playrax.ask(), what there is to say goes out to its server.
export const base = new URL("..", import.meta.url).href.replace(/\/$/, "");
export const here = {};                 // what there is only one of: the client, whose it is, and what is open

let last = Promise.resolve();           // one after the other, so that nothing old comes after something new
export function say(what, about = {}) {
    const body = JSON.stringify({ what, ...about });
    last = last.then(() => fetch(`${base}/said`, { method: "POST", body })).then((a) => a.ok, () => false);
    return last;
}

export async function put(name, blob) {
    const answer = await fetch(`${base}/file/${name}`, { method: "POST", body: new Blob([blob], { type: "text/plain" }) });
    if (!answer.ok) throw new Error("the file could not be put down");
    return name;
}

// What went wrong, for somebody to read: a word Playrax has a text for, and what the server said.
export function wrong(e) {
    const code = e?.errcode ?? e?.data?.errcode ?? "";
    const name = e?.name ?? "";
    const kind = code === "M_FORBIDDEN" ? "forbidden" : code === "M_LIMIT_EXCEEDED" ? "slower" : code === "M_UNKNOWN_TOKEN" ? "out" : code === "M_TOO_LARGE" ? "large" : code === "M_NOT_FOUND" ? "nowhere" : name === "ConnectionError" || e instanceof TypeError ? "unreachable" : e?.kind ?? "";
    return { kind, code, words: String(e?.data?.error ?? e?.error ?? e?.message ?? e ?? "").slice(0, 300) };
}

export class Trouble extends Error {
    constructor(kind, words = "") {
        super(words || kind);
        this.kind = kind;
    }
}

// Have something done a moment after it was first asked for, and once, however often that was.
export function soon(ms, run) {
    let timer = 0;
    return () => {
        if (!timer) timer = setTimeout(() => ((timer = 0), run()), ms);
    };
}
