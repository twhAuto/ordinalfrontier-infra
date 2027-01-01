// A private stand-in for Sigstore's public transparency log (Rekor v1). Cosign and Kyverno refuse a
// signature that no trusted log has recorded, and test signatures must not enter the public log, which
// is permanent. It makes its own signing key, keeps nothing, and answers:
//   POST /api/v1/log/entries    records a signature, as Cosign expects
//   GET  /api/v1/log/publicKey  the key that Kyverno has to trust
//   GET  /trusted-root.json     the same key as a Sigstore trusted root, for Cosign
// Each entry is the only one of its own tree, which makes every proof of inclusion empty.
const crypto = require('node:crypto');
const http = require('node:http');

const ORIGIN = 'image-rejection.test';
const {privateKey, publicKey} = crypto.generateKeyPairSync('ec', {namedCurve: 'P-256'});
const publicBytes = publicKey.export({type: 'spki', format: 'der'});
const sha256 = (...parts) => parts.reduce((hash, part) => hash.update(part), crypto.createHash('sha256')).digest();
const sign = data => crypto.sign('sha256', Buffer.from(data), privateKey);
const logID = sha256(publicBytes);

// JSON with sorted keys and no spaces, which is what a log signs.
const canonical = value => JSON.stringify(value, (_, item) =>
  item && typeof item === 'object' && !Array.isArray(item) ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => a < b ? -1 : 1)) : item);

// A log stores the hashes of an attestation, not its content.
function recorded({apiVersion, kind, spec}) {
  if (kind === 'hashedrekord') return {apiVersion, kind, spec};
  if (kind !== 'dsse') throw new Error(`Unsupported entry: ${kind}`);
  const envelope = JSON.parse(spec.proposedContent.envelope);
  const digest = data => ({algorithm: 'sha256', value: sha256(data).toString('hex')});
  return {apiVersion, kind, spec: {
    envelopeHash: digest(spec.proposedContent.envelope),
    payloadHash: digest(Buffer.from(envelope.payload, 'base64')),
    signatures: envelope.signatures.map(({sig}) => ({signature: sig, verifier: spec.proposedContent.verifiers[0]})),
  }};
}

function record(proposed) {
  const body = Buffer.from(canonical(recorded(proposed)));
  const leaf = sha256(Buffer.from([0]), body);
  const entry = {body: body.toString('base64'), integratedTime: Math.floor(Date.now() / 1000), logID: logID.toString('hex'), logIndex: 0};
  const note = `${ORIGIN}\n1\n${leaf.toString('base64')}\n`;
  const checkpoint = `${note}\n\u2014 ${ORIGIN} ${Buffer.concat([logID.subarray(0, 4), sign(note)]).toString('base64')}\n`;
  return ['1'.padStart(16, '0') + leaf.toString('hex'), {...entry, verification: {
    signedEntryTimestamp: sign(canonical(entry)).toString('base64'),
    inclusionProof: {checkpoint, hashes: [], logIndex: 0, rootHash: leaf.toString('hex'), treeSize: 1},
  }}];
}

const trustedRoot = {
  mediaType: 'application/vnd.dev.sigstore.trustedroot+json;version=0.1',
  tlogs: [{
    baseUrl: `https://${ORIGIN}`, hashAlgorithm: 'SHA2_256', logId: {keyId: logID.toString('base64')},
    publicKey: {rawBytes: publicBytes.toString('base64'), keyDetails: 'PKIX_ECDSA_P256_SHA_256', validFor: {start: '2020-01-01T00:00:00Z'}},
  }],
};

http.createServer(async (request, response) => {
  const answer = (status, type, text, headers = {}) => response.writeHead(status, {'Content-Type': type, ...headers}).end(text);
  try {
    const route = `${request.method} ${request.url}`;
    if (route === 'GET /trusted-root.json') return answer(200, 'application/json', JSON.stringify(trustedRoot));
    if (route === 'GET /api/v1/log/publicKey') return answer(200, 'application/x-pem-file', publicKey.export({type: 'spki', format: 'pem'}));
    if (route !== 'POST /api/v1/log/entries') return answer(404, 'text/plain', 'not found');
    const [uuid, entry] = record(JSON.parse(Buffer.concat(await request.toArray())));
    return answer(201, 'application/json', JSON.stringify({[uuid]: entry}), {Location: `/api/v1/log/entries/${uuid}`});
  } catch (error) {
    return answer(400, 'application/json', JSON.stringify({code: 400, message: error.message}));
  }
}).listen(3000);
for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => process.exit());
