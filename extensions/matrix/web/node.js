// Reads what is written for node: a file says what it needs with require(), and what it has with module.exports.
const base = new URL("../part/", import.meta.url).href;
const words = new Map();       // the files, by their path, as text
const made = new Map();        // and what they have

const join = (from, to) => new URL(to, "http://x/" + from).pathname.slice(1);
const outside = { events: "events/events.js" };

async function find(path) {
    // "lib/one", "lib/one.js" and, for a folder, "lib/" and what is in it under the name every folder has
    for (const one of path.endsWith("/") ? [path + "index.js"] : /\.(js|json)$/.test(path) ? [path] : [path + ".js", path + "/index.js"]) {
        if (words.has(one)) return one;
        const answer = await fetch(base + one);
        if (answer.ok) {
            words.set(one, await answer.text());
            return one;
        }
    }
    throw new Error("there is no " + path);
}

const known = new Map();       // what a file calls another, and which one that is
async function gather(path) {
    const here = await find(path);
    if (known.has(here)) return here;
    const names = new Map();
    known.set(here, names);
    if (here.endsWith(".json")) return here;
    const wanted = [...words.get(here).matchAll(/\brequire\(["']([^"']+)["']\)/g)].map((m) => m[1]);
    await Promise.all([...new Set(wanted)].map(async (name) => names.set(name, await gather(outside[name] ?? join(here, name)))));
    return here;
}

function run(path) {
    if (made.has(path)) return made.get(path).exports;
    const module = { exports: {} };
    made.set(path, module);
    if (path.endsWith(".json")) module.exports = JSON.parse(words.get(path));
    else new Function("module", "exports", "require", "global", words.get(path) + "\n//# sourceURL=" + path)(module, module.exports, (name) => run(known.get(path).get(name)), globalThis);
    return module.exports;
}

export async function read(path) {
    return run(await gather(path));
}
