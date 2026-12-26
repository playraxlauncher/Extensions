// Who is who: this device made known to the others, people compared with, and the keys kept so that nothing old is lost.
import { AllDevicesIsolationMode, CryptoEvent, decodeRecoveryKey, deriveRecoveryKeyFromPassphrase, OnlySignedDevicesIsolationMode, VerificationPhase, VerificationRequestEvent, VerifierEvent } from "matrix-js-sdk/lib/crypto-api/index.js";
import { here, say, soon, Trouble } from "./talk.js";

const SAS = "m.sas.v1";
let unlocked = null;                    // the key to what is kept on the server, for as long as it is needed
let asked = null;                       // the comparing that goes on: there is one at a time
let shown = null;                       // what is to be compared

export const callbacks = {
    getSecretStorageKey: async ({ keys }) => (unlocked && unlocked[0] in keys ? unlocked : null),
    cacheSecretStorageKey: (id, _about, key) => { unlocked = [id, key]; },
};

// "good" when this device is known to the others, "new" for an account that has no keys yet, "prove" for one that has them somewhere else.
export async function stand() {
    const { client } = here, crypto = client.getCrypto(), me = client.getUserId();
    if (!crypto) return { how: "none" };
    const [device, has, storage, backup, status] = await Promise.all([crypto.getDeviceVerificationStatus(me, client.getDeviceId()), crypto.userHasCrossSigningKeys(me, true).catch(() => false), client.secretStorage.getDefaultKeyId().catch(() => null), crypto.getActiveSessionBackupVersion(), crypto.getCrossSigningStatus()]);
    const signed = Boolean(device?.crossSigningVerified);
    return { how: signed ? "good" : has ? "prove" : "new", recovery: Boolean(storage) && status.privateKeysInSecretStorage, backup: Boolean(backup), device: client.getDeviceId(), key: (await crypto.getOwnDeviceKeys()).ed25519 };
}

// All the keys that are kept on the server, at once. Without this the library asks for one after the other, whenever a
// message needs it, and a room with a long past stays locked for minutes. It is done once for each device and backup.
let fetching = null;
export function keys(again = false) {
    const { client, session } = here, crypto = client?.getCrypto();
    if (!crypto || fetching) return fetching;
    fetching = (async () => {
        await crypto.checkKeyBackupAndEnable();
        const version = await crypto.getActiveSessionBackupVersion();
        if (!version || !again && session.keys === version || !(await crypto.getSessionBackupPrivateKey())) return;
        let last = 0;
        const got = await crypto.restoreKeyBackup({ progressCallback: (p) => {
            if (p.total && Date.now() - last > 400) last = Date.now(), say("keys", { done: p.successes + p.failures, of: p.total });
        } });
        if (here.client !== client) return;
        session.keys = version;
        await say("session", { session });
        say("keys", { done: got.imported, of: got.imported, over: true });
    })().catch((e) => {
        console.warn("the keys could not be fetched", e);
        say("keys", { done: 0, of: 0, over: true });
    }).finally(() => { fetching = null; });
    return fetching;
}

let before = "";
export const tell = soon(300, async () => {
    if (!here.client || !here.synced) return;
    const now = await stand().catch(() => null), words = JSON.stringify(now);
    if (now && words !== before) before = words, say("trust", { trust: now });
});

// Something the server wants the password for once more. It is asked with it, and nothing keeps it.
const proven = (password) => async (ask) => {
    try {
        return await ask(null);
    } catch (e) {
        const { session, flows } = e?.data ?? {};
        if (e?.httpStatus !== 401 || !flows) throw e;
        if (!flows.some((f) => f.stages?.length === 1 && f.stages[0] === "m.login.password")) throw new Trouble("elsewhere", e.data?.params?.["m.oauth"]?.url ?? e.data?.params?.["org.matrix.cross_signing_reset"]?.url ?? "");
        if (!password) throw new Trouble("password");
        return ask({ type: "m.login.password", identifier: { type: "m.id.user", user: here.client.getUserId() }, password, session });
    }
};

// ── comparing ──
function phase() {
    if (!asked) return { how: "" };
    const r = asked.request, p = r.phase;
    return {
        how: p === VerificationPhase.Done ? "done" : p === VerificationPhase.Cancelled ? "off" : shown ? (asked.agreed ? "waiting" : "compare") : p >= VerificationPhase.Ready ? "ready" : r.initiatedByMe || r.accepting ? "waiting" : "asked",
        mine: r.initiatedByMe, self: r.isSelfVerification, who: r.otherUserId, name: here.client.getUser(r.otherUserId)?.displayName ?? r.otherUserId, device: r.otherDeviceId ?? "", signs: shown?.emoji?.map(([sign, name]) => [sign, name]) ?? [], numbers: shown?.decimal ?? [],
        why: r.cancellationCode ?? "", byMe: r.cancellingUserId === here.client.getUserId(),
    };
}

function hold(request) {
    if (asked && asked.request !== request && asked.request.pending) return request.cancel().catch(() => {});
    asked = { request, heard: false, agreed: false };
    shown = null;
    const look = async () => {
        if (asked?.request !== request) return;
        const verifier = request.verifier;
        if (verifier && !asked.heard) {
            asked.heard = true;
            const show = (sas) => { shown = sas.sas; asked.sas = sas; say("compare", phase()); };
            verifier.on(VerifierEvent.ShowSas, show);
            if (verifier.getShowSasCallbacks()) show(verifier.getShowSasCallbacks());
            verifier.verify().then(() => tell(), () => {}).finally(() => say("compare", phase()));
        } else if (!verifier && request.phase === VerificationPhase.Ready && request.initiatedByMe && !asked.begun) {      // who has asked begins
            asked.begun = true;
            await request.startVerification(SAS).catch(() => {});
            return look();
        }
        say("compare", phase());
        if (request.phase === VerificationPhase.Done) tell();
    };
    request.on(VerificationRequestEvent.Change, look);
    return look();
}

export function listen(client) {
    client.on(CryptoEvent.VerificationRequestReceived, (request) => hold(request));
    for (const what of [CryptoEvent.UserTrustStatusChanged, CryptoEvent.KeysChanged, CryptoEvent.KeyBackupStatus, CryptoEvent.DevicesUpdated]) client.on(what, tell);
    client.on(CryptoEvent.KeyBackupDecryptionKeyCached, () => setTimeout(keys, 500));       // another device of theirs has just handed it over
    client.on(CryptoEvent.KeyBackupSessionsRemaining, (left) => say("backing", { left }));
}

export function begin(strict) {
    here.client.getCrypto().setDeviceIsolationMode(strict ? new OnlySignedDevicesIsolationMode() : new AllDevicesIsolationMode(true));
}

export function forget() {
    unlocked = asked = shown = null;
    before = "";
}

async function unlock(words) {
    const { client } = here, found = await client.secretStorage.getKey();
    if (!found) throw new Trouble("nokey");
    const [id, about] = found;
    let key = null;
    try {
        key = decodeRecoveryKey(words.trim());
    } catch {
        if (about.passphrase) key = await deriveRecoveryKeyFromPassphrase(words, about.passphrase.salt, about.passphrase.iterations, about.passphrase.bits);
    }
    if (!key || !(await client.secretStorage.checkKey(key, about))) throw new Trouble("wrongkey");
    unlocked = [id, key];
}

export const does = {
    stand,
    // An account that has no keys yet, or that has lost all of them: new ones, and a key to write down.
    async begin({ password, anew }) {
        const crypto = here.client.getCrypto(), auth = proven(password);
        if (anew) await crypto.resetEncryption(auth);
        else await crypto.bootstrapCrossSigning({ authUploadDeviceSigningKeys: auth });
        const made = await crypto.createRecoveryKeyFromPassphrase();
        await crypto.bootstrapSecretStorage({ createSecretStorageKey: async () => made, setupNewSecretStorage: true, setupNewKeyBackup: anew || !(await crypto.getKeyBackupInfo()) });
        await crypto.checkKeyBackupAndEnable();
        unlocked = null;
        tell();
        return { key: made.encodedPrivateKey };
    },
    // This device proves with the key somebody has written down that it is theirs.
    async recover({ words }) {
        await unlock(words);
        const crypto = here.client.getCrypto();
        try {
            await crypto.bootstrapCrossSigning({});
            await crypto.loadSessionBackupPrivateKeyFromSecretStorage().catch(() => {});
            await crypto.checkKeyBackupAndEnable();
        } finally {
            unlocked = null;
        }
        keys(true);
        tell();
        return stand();
    },
    // A new key to write down, for the keys there are.
    async rekey() {
        const crypto = here.client.getCrypto(), made = await crypto.createRecoveryKeyFromPassphrase();
        await crypto.bootstrapSecretStorage({ createSecretStorageKey: async () => made, setupNewSecretStorage: true, setupNewKeyBackup: !(await crypto.getActiveSessionBackupVersion()) });
        unlocked = null;
        tell();
        return { key: made.encodedPrivateKey };
    },
    async prove() {                      // with another device of theirs
        await hold(await here.client.getCrypto().requestOwnUserVerification());
    },
    async compare({ who, device }) {
        const crypto = here.client.getCrypto();
        if (device) return void (await hold(await crypto.requestDeviceVerification(who, device)));
        const room = here.client.getRooms().find((r) => r.getMyMembership() === "join" && (here.client.getAccountData("m.direct")?.getContent()?.[who] ?? []).includes(r.roomId));
        if (!room) throw new Trouble("nochat");
        await hold(await crypto.requestVerificationDM(who, room.roomId));
    },
    accept: () => asked?.request.accept(),
    async same() {
        if (!asked?.sas) return;
        asked.agreed = true;
        say("compare", phase());
        await asked.sas.confirm();
    },
    differ: () => asked?.sas?.mismatch(),
    async stop() {
        const was = asked;
        asked = shown = null;
        say("compare", phase());
        if (was?.request.pending) await was.request.cancel().catch(() => {});
    },
    async about({ who }) {
        const crypto = here.client.getCrypto(), status = await crypto.getUserVerificationStatus(who), devices = (await crypto.getUserDeviceInfo([who], true)).get(who) ?? new Map();
        const some = await Promise.all([...devices.values()].map(async (d) => ({ id: d.deviceId, name: d.displayName ?? "", good: Boolean((await crypto.getDeviceVerificationStatus(who, d.deviceId))?.crossSigningVerified) })));
        return { good: status.isVerified(), was: status.wasCrossSigningVerified(), changed: status.needsUserApproval, keys: await crypto.userHasCrossSigningKeys(who, true).catch(() => false), devices: some };
    },
    async accept_change({ who }) {
        const crypto = here.client.getCrypto(), status = await crypto.getUserVerificationStatus(who);
        await (status.wasCrossSigningVerified() ? crypto.withdrawVerificationRequirement(who) : crypto.pinCurrentUserIdentity(who));
    },
    // ── keys as a file, encrypted with a password, as every other program of Matrix's reads and writes it ──
    async export_keys({ password }) {
        const { OlmMachine } = await import("@matrix-org/matrix-sdk-crypto-wasm");
        return OlmMachine.encryptExportedRoomKeys(await here.client.getCrypto().exportRoomKeysAsJson(), password, 500000);
    },
    async import_keys({ words, password }) {
        const { OlmMachine } = await import("@matrix-org/matrix-sdk-crypto-wasm");
        let keys;
        try {
            keys = OlmMachine.decryptExportedRoomKeys(words, password);
        } catch {
            throw new Trouble("wrongkey");
        }
        await here.client.getCrypto().importRoomKeysAsJson(keys);
        return JSON.parse(keys).length;
    },
    // ── the devices of the account ──
    async devices() {
        const { client } = here, crypto = client.getCrypto(), me = client.getUserId(), { devices } = await client.getDevices();
        return Promise.all(devices.map(async (d) => ({ id: d.device_id, name: d.display_name ?? "", seen: d.last_seen_ts ?? 0, from: d.last_seen_ip ?? "", here: d.device_id === client.getDeviceId(), good: Boolean((await crypto.getDeviceVerificationStatus(me, d.device_id).catch(() => null))?.crossSigningVerified) })));
    },
    rename_device: ({ id, name }) => here.client.setDeviceDetails(id, { display_name: name }),
    drop_devices: ({ ids, password }) => proven(password)((auth) => here.client.deleteMultipleDevices(ids, auth ?? undefined)),
    strict: ({ on }) => begin(on),
    shun: ({ on }) => void (here.client.getCrypto().globalBlacklistUnverifiedDevices = on),
};
