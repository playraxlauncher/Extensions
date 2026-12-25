// What an event says, in a form Playrax can paint: plain words, and a small and safe part of HTML.
const KEPT = new Set(["B", "STRONG", "I", "EM", "U", "S", "DEL", "STRIKE", "CODE", "PRE", "BLOCKQUOTE", "UL", "OL", "LI", "P", "BR", "H1", "H2", "H3", "H4", "H5", "H6", "HR", "SUB", "SUP", "TABLE", "THEAD", "TBODY", "TR", "TH", "TD", "A", "SPAN", "FONT", "DIV"]);
const GONE = new Set(["MX-REPLY", "SCRIPT", "STYLE", "TEMPLATE", "IFRAME", "OBJECT", "EMBED", "NOSCRIPT", "SVG", "MATH"]);
const DEPTH = 60;                       // nothing sensible is nested any further

const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

export function address(href) {
    try {
        const url = new URL(href);
        return ["https:", "http:", "mailto:", "matrix:"].includes(url.protocol) ? url.href : "";
    } catch {
        return "";
    }
}

// Whom or what a link of Matrix's leads to: "@ann:here", "#room:here" or "!id:here".
export function target(href) {
    const found = /^https:\/\/matrix\.to\/#\/([^/?]+)/.exec(href);
    try {
        return found ? decodeURIComponent(found[1]) : "";
    } catch {
        return "";
    }
}

// An address that nobody has made a link of is one all the same.
const linked = (words) => {
    let out = "", at = 0;
    for (const m of words.matchAll(/https?:\/\/[^\s<>"']+[^\s<>"'.,;:!?)\]}]/g)) {
        out += esc(words.slice(at, m.index)) + `<a href="${esc(m[0])}">${esc(m[0])}</a>`;
        at = m.index + m[0].length;
    }
    return out + esc(words.slice(at));
};

function clean(node, depth) {
    let out = "";
    for (const one of node.childNodes) {
        if (one.nodeType === Node.TEXT_NODE) out += one.parentElement?.closest("a, code, pre") ? esc(one.nodeValue) : linked(one.nodeValue);
        else if (one.nodeType === Node.ELEMENT_NODE && depth < DEPTH) {
            const tag = one.tagName.toUpperCase();
            if (GONE.has(tag)) continue;
            const inside = clean(one, depth + 1);
            if (tag === "IMG") out += esc(one.getAttribute("alt") || one.getAttribute("title") || "");
            else if (tag === "BR" || tag === "HR") out += `<${tag.toLowerCase()}>`;
            else if (tag === "A") {
                const href = address(one.getAttribute("href") ?? "");
                out += href ? `<a href="${esc(href)}">${inside}</a>` : inside;
            } else if (tag === "SPAN" && one.hasAttribute("data-mx-spoiler")) out += `<a href="${esc("spoiler:" + encodeURIComponent(one.textContent.slice(0, 2000)).replace(/'/g, "%27"))}">${"▒".repeat(Math.min(24, Math.max(3, one.textContent.length)))}</a>`;
            else if (tag === "SPAN" || tag === "FONT" || tag === "DIV") out += tag === "DIV" ? `<p>${inside}</p>` : inside;
            else if (KEPT.has(tag)) out += `<${tag.toLowerCase()}>${inside}</${tag.toLowerCase()}>`;
            else out += inside;
        }
    }
    return out;
}

export function html(formatted) {
    return clean(new DOMParser().parseFromString(formatted, "text/html").body, 0);
}

// What was written as an answer has what it answers in front of it, for programs that know no answers.
export function plain(body, answers) {
    if (!answers || !body.startsWith("> ")) return body;
    const lines = body.split("\n");
    while (lines.length && lines[0].startsWith("> ")) lines.shift();
    return lines.join("\n").replace(/^\n/, "");
}

const text = (v, most = 60000) => (typeof v === "string" ? v.slice(0, most) : "");
const number = (v) => (Number.isFinite(v) && v >= 0 ? Math.round(v) : 0);
export const FILES = { "m.image": "image", "m.video": "video", "m.audio": "audio", "m.file": "file" };

export function media(content, kind) {
    const info = content.info ?? {};
    const named = text(content.filename ?? content.body, 300) || "file";
    return {
        name: named, size: number(info.size), type: text(info.mimetype, 100), wide: number(info.w), tall: number(info.h), long: number(info.duration ?? content["org.matrix.msc1767.audio"]?.duration),
        thumb: Boolean(info.thumbnail_file || info.thumbnail_url), voice: Boolean(content["org.matrix.msc3245.voice"]),
        wave: (content["org.matrix.msc1767.audio"]?.waveform ?? []).filter(Number.isFinite).slice(0, 120).map((n) => Math.max(0, Math.min(1024, Math.round(n)))), kind,
    };
}

export function poll(content) {
    const about = content["m.poll"] ?? content["m.poll.start"] ?? content["org.matrix.msc3381.poll.start"];
    if (!about) return null;
    const said = (v) => text(typeof v === "string" ? v : v?.["m.text"]?.[0]?.body ?? v?.["org.matrix.msc1767.text"] ?? v?.body ?? "", 500);
    return { asks: said(about.question), most: Math.max(1, number(about.max_selections) || 1), open: !String(about.kind ?? "").endsWith("undisclosed"), answers: (about.answers ?? []).slice(0, 20).map((a) => ({ id: String(a["m.id"] ?? a.id ?? ""), words: said(a) })) };
}

// kind, words and html of something that was written. Null for what is not that.
export function written(type, content, answers) {
    if (type === "m.sticker") return { kind: "sticker", text: text(content.body, 300), html: "", file: media(content, "sticker") };
    if (type.endsWith("poll.start")) {
        const about = poll(content);
        return about ? { kind: "poll", text: about.asks, html: "", poll: about } : null;
    }
    if (type !== "m.room.message") return null;
    const sort = content.msgtype;
    if (typeof sort !== "string") return null;
    const words = plain(text(content.body), answers);
    const rich = content.format === "org.matrix.custom.html" && typeof content.formatted_body === "string" ? html(content.formatted_body.slice(0, 200000)) : "";
    if (sort in FILES) {
        const caption = content.filename && content.filename !== content.body;
        return { kind: FILES[sort], text: caption ? words : "", html: caption ? rich : "", file: media(content, FILES[sort]) };
    }
    if (sort === "m.location") return { kind: "place", text: words, html: "", place: text(content.geo_uri ?? content["m.location"]?.uri, 200) };
    if (sort.startsWith("m.key.verification")) return null;
    return { kind: sort === "m.emote" ? "emote" : sort === "m.notice" ? "notice" : "text", text: words, html: rich };
}
