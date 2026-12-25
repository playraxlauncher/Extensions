// Pictures and files: fetched with the account's right to them, taken out of their encryption, and put where Playrax finds them.
import { here, put, Trouble } from "./talk.js";

const bytes = (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
const letters = (b) => {
    let out = "";
    for (let i = 0; i < b.length; i += 8192) out += String.fromCharCode(...b.subarray(i, i + 8192));
    return btoa(out).replace(/=+$/, "");
};
const forUrl = (s) => s.replace(/\+/g, "-").replace(/\//g, "_");

async function get(mxc, side = 0) {
    const { client } = here;
    const how = side ? [side, side, "scale"] : [undefined, undefined, undefined];
    let answer = null;
    for (const signed of [true, false]) {                // servers that are older have no way for those who are signed in
        const url = client.mxcUrlToHttp(mxc, ...how, false, true, signed);
        if (!url) throw new Trouble("nowhere");
        const ask = () => fetch(url, signed ? { headers: { Authorization: `Bearer ${client.getAccessToken()}` } } : {});
        answer = await ask();
        if (answer.status === 401 && signed) {            // the right to it has run out, and any other question gets a new one
            await client.whoami();
            answer = await ask();
        }
        if (answer.ok) return answer.arrayBuffer();
        if (answer.status !== 404 && answer.status !== 400) break;
    }
    throw new Trouble(answer?.status === 404 ? "nowhere" : "unreachable", `HTTP ${answer?.status}`);
}

export async function decrypt(data, file) {
    const sum = letters(new Uint8Array(await crypto.subtle.digest("SHA-256", data)));
    if (!file.hashes?.sha256 || sum !== file.hashes.sha256.replace(/=+$/, "")) throw new Trouble("changed", "the file is not what was sent");
    const key = await crypto.subtle.importKey("jwk", file.key, "AES-CTR", false, ["decrypt"]);
    return crypto.subtle.decrypt({ name: "AES-CTR", counter: bytes(file.iv), length: 64 }, key, data);
}

export async function encrypt(data) {
    const key = await crypto.subtle.generateKey({ name: "AES-CTR", length: 256 }, true, ["encrypt", "decrypt"]);
    const iv = new Uint8Array(16);
    crypto.getRandomValues(iv.subarray(0, 8));            // the rest counts the blocks, and begins at nothing
    const hidden = await crypto.subtle.encrypt({ name: "AES-CTR", counter: iv, length: 64 }, key, data);
    const jwk = await crypto.subtle.exportKey("jwk", key);
    return { hidden, file: { v: "v2", key: { kty: jwk.kty, k: jwk.k, alg: "A256CTR", ext: true, key_ops: ["encrypt", "decrypt"] }, iv: letters(iv), hashes: { sha256: letters(new Uint8Array(await crypto.subtle.digest("SHA-256", hidden))) } } };
}

// Somebody's face or a room's: not encrypted, and small.
export async function picture({ mxc, name, side }) {
    return put(name, await get(mxc, side ?? 128));
}

export async function file({ room, id, name, thumb }) {
    const event = await here.find(room, id);
    const content = event?.getContent() ?? {};
    const info = content.info ?? {};
    const hidden = thumb ? info.thumbnail_file : content.file;
    const open = thumb ? info.thumbnail_url : content.url;
    if (hidden?.url) return put(name, await decrypt(await get(hidden.url), hidden));
    if (!open) throw new Trouble("nowhere");
    return put(name, await get(open));
}

const loaded = (element, event) => new Promise((good, bad) => {
    element.addEventListener(event, good, { once: true });
    element.addEventListener("error", () => bad(new Error("not to be read")), { once: true });
});

// How large it is, and a small one of it for whoever has not fetched the whole.
async function measure(blob, kind) {
    const url = URL.createObjectURL(blob);
    try {
        let from, wide, tall, long = 0;
        if (kind === "image") {
            from = await createImageBitmap(blob);
            [wide, tall] = [from.width, from.height];
        } else {
            from = document.createElement(kind);
            from.muted = true;
            from.preload = "auto";
            from.src = url;
            await Promise.race([loaded(from, kind === "video" ? "loadeddata" : "loadedmetadata"), new Promise((_, bad) => setTimeout(bad, 8000, new Error("too slow")))]);
            [wide, tall, long] = [from.videoWidth ?? 0, from.videoHeight ?? 0, Number.isFinite(from.duration) ? Math.round(from.duration * 1000) : 0];
        }
        const info = { ...(wide ? { w: wide, h: tall } : {}), ...(long ? { duration: long } : {}) };
        const share = Math.min(1, 800 / (wide || 1), 600 / (tall || 1));
        if (!wide || (kind === "image" && share === 1 && blob.size < 400000)) return { info };
        const canvas = new OffscreenCanvas(Math.max(1, Math.round(wide * share)), Math.max(1, Math.round(tall * share)));
        canvas.getContext("2d").drawImage(from, 0, 0, canvas.width, canvas.height);
        const small = await canvas.convertToBlob({ type: blob.type === "image/png" ? "image/png" : "image/jpeg", quality: 0.82 });
        return { info, small: small.size < blob.size ? small : null, wide: canvas.width, tall: canvas.height };
    } catch {
        return { info: {} };
    } finally {
        URL.revokeObjectURL(url);
    }
}

async function up(blob, hidden, name) {
    if (!hidden) return { url: (await here.client.uploadContent(blob, { name, type: blob.type })).content_uri };
    const made = await encrypt(await blob.arrayBuffer());
    const { content_uri } = await here.client.uploadContent(new Blob([made.hidden]), { includeFilename: false, type: "application/octet-stream" });
    return { file: { ...made.file, url: content_uri } };
}

// The content of a message with a file in it. In a room that is encrypted the file is as well, and its name goes nowhere else.
export async function attach({ address, name, type, voice, wave, long, words, formatted }, hidden) {
    const answer = await fetch(address);
    if (!answer.ok) throw new Trouble("nowhere");
    const blob = new Blob([await answer.arrayBuffer()], { type: type || "application/octet-stream" });
    const most = (await here.client.getMediaConfig(true).catch(() => ({})))["m.upload.size"];
    if (most && blob.size > most) throw new Trouble("large", `${Math.floor(most / 1048576)} MB`);
    const kind = type.startsWith("image/") && type !== "image/svg+xml" ? "image" : type.startsWith("video/") ? "video" : type.startsWith("audio/") ? "audio" : "file";
    const about = kind === "file" ? { info: {} } : await measure(blob, kind);
    const info = { size: blob.size, mimetype: blob.type, ...about.info };
    if (long) info.duration = long;
    if (about.small) {
        const small = await up(about.small, hidden, "thumbnail");
        Object.assign(info, small.file ? { thumbnail_file: small.file } : { thumbnail_url: small.url }, { thumbnail_info: { w: about.wide, h: about.tall, size: about.small.size, mimetype: about.small.type } });
    }
    const content = { msgtype: `m.${kind}`, body: words || name, filename: name, info, ...(await up(blob, hidden, name)) };
    if (words && formatted) Object.assign(content, { format: "org.matrix.custom.html", formatted_body: formatted });
    if (voice) Object.assign(content, { "org.matrix.msc3245.voice": {}, "org.matrix.msc1767.audio": { duration: long, waveform: wave } });
    return content;
}

export async function face(address, type) {              // a new one for somebody or for a room
    const answer = await fetch(address);
    return (await here.client.uploadContent(new Blob([await answer.arrayBuffer()], { type }), { type, includeFilename: false })).content_uri;
}

export const whole = (mxc) => get(mxc);
