import 'webauthn-polyfills';

let autofillAbortController = new AbortController();

interface WebAuthnStatic {
	getClientCapabilities?: () => Promise<Record<string, boolean>>;
	parseCreationOptionsFromJSON: (opts: unknown) => PublicKeyCredentialCreationOptions;
	parseRequestOptionsFromJSON: (opts: unknown) => PublicKeyCredentialRequestOptions;
	signalUnknownCredential?: (opts: { rpId: string; credentialId: string }) => Promise<void>;
}

export async function canUsePasskeys(): Promise<boolean> {
	if (typeof window === 'undefined' || !('PublicKeyCredential' in window)) return false;
	const PK = PublicKeyCredential as unknown as WebAuthnStatic;
	if (!PK.getClientCapabilities) return false;
	try {
		const caps = await PK.getClientCapabilities();
		return Boolean(caps.passkeyPlatformAuthenticator && caps.conditionalGet);
	} catch {
		return false;
	}
}

export async function registerNewPasskey(
	friendlyName = 'Passkey',
	isPromotion = false
): Promise<{ ok: boolean; message: string }> {
	if (!(await canUsePasskeys())) {
		return { ok: false, message: 'Passkeys are not supported on this browser or device.' };
	}

	const PK = PublicKeyCredential as unknown as WebAuthnStatic;
	const optsRes = await fetch('/api/auth/passkey/register/options', {
		method: 'POST',
		credentials: 'include',
		headers: { 'content-type': 'application/json' },
		body: JSON.stringify({ promotion: isPromotion })
	});
	if (!optsRes.ok) {
		return { ok: false, message: 'Could not initialize passkey registration.' };
	}
	const creationOptionsJSON = await optsRes.json();
	const publicKey = PK.parseCreationOptionsFromJSON(creationOptionsJSON);

	let credential: Credential | null = null;
	try {
		credential = await navigator.credentials.create({ publicKey });
	} catch (err) {
		const e = err as DOMException;
		if (e.name === 'InvalidStateError') {
			return { ok: false, message: 'A passkey is already registered on this device.' };
		}
		if (e.name === 'SecurityError') {
			return { ok: false, message: 'Passkey RP ID or HTTPS Secure Context mismatch.' };
		}
		return { ok: false, message: 'Passkey creation was cancelled.' };
	}

	if (!credential) {
		return { ok: false, message: 'No passkey credential returned.' };
	}

	const encodedResponse = (credential as PublicKeyCredential & { toJSON: () => { id: string } }).toJSON();
	const serverRpId = publicKey.rp.id;

	try {
		const verifyRes = await fetch('/api/auth/passkey/register/verify', {
			method: 'POST',
			credentials: 'include',
			headers: { 'content-type': 'application/json' },
			body: JSON.stringify({ credential: encodedResponse, name: friendlyName })
		});
		if (!verifyRes.ok) {
			if (PK.signalUnknownCredential && serverRpId) {
				await PK.signalUnknownCredential({
					rpId: serverRpId,
					credentialId: encodedResponse.id
				});
			}
			const detail = await verifyRes.json().catch(() => ({}));
			return { ok: false, message: detail.detail || 'Passkey verification failed.' };
		}
		return { ok: true, message: 'Passkey registered.' };
	} catch {
		if (PK.signalUnknownCredential && serverRpId) {
			await PK.signalUnknownCredential({
				rpId: serverRpId,
				credentialId: encodedResponse.id
			});
		}
		return { ok: false, message: 'Network error verifying passkey.' };
	}
}

export async function initializeConditionalPasskeyLogin(onAuthenticated: () => void): Promise<void> {
	if (typeof window === 'undefined' || !('PublicKeyCredential' in window)) return;
	const PK = PublicKeyCredential as unknown as WebAuthnStatic;
	if (!PK.getClientCapabilities) return;

	const caps = await PK.getClientCapabilities().catch(() => ({ conditionalGet: false }));
	if (caps.conditionalGet !== true) return;

	const optsRes = await fetch('/api/auth/passkey/login/options', {
		method: 'POST',
		credentials: 'include'
	}).catch(() => null);
	if (!optsRes || !optsRes.ok) return;

	const loginOptionsJSON = await optsRes.json();
	const publicKey = PK.parseRequestOptionsFromJSON(loginOptionsJSON);

	try {
		const credential = await navigator.credentials.get({
			publicKey,
			signal: autofillAbortController.signal,
			mediation: 'conditional' as CredentialMediationRequirement
		});
		if (!credential) return;
		const encoded = (credential as PublicKeyCredential & { toJSON: () => { id: string } }).toJSON();
		const verifyRes = await fetch('/api/auth/passkey/login/verify', {
			method: 'POST',
			credentials: 'include',
			headers: { 'content-type': 'application/json' },
			body: JSON.stringify({ credential: encoded })
		});
		if (!verifyRes.ok) {
			if (verifyRes.status === 404 && PK.signalUnknownCredential && publicKey.rpId) {
				await PK.signalUnknownCredential({
					rpId: publicKey.rpId,
					credentialId: encoded.id
				});
			}
			return;
		}
		onAuthenticated();
	} catch (err) {
		const e = err as DOMException;
		if (e.name === 'NotAllowedError' || e.name === 'AbortError') return;
	}
}

export async function signInWithPasskeyButton(): Promise<{ ok: boolean; message?: string }> {
	if (typeof window === 'undefined' || !('PublicKeyCredential' in window)) {
		return { ok: false, message: 'Passkeys are not supported in this browser.' };
	}
	const PK = PublicKeyCredential as unknown as WebAuthnStatic;

	autofillAbortController.abort();
	autofillAbortController = new AbortController();

	const optsRes = await fetch('/api/auth/passkey/login/options', {
		method: 'POST',
		credentials: 'include'
	});
	if (!optsRes.ok) {
		return { ok: false, message: 'Could not start passkey sign-in.' };
	}
	const loginOptionsJSON = await optsRes.json();
	const publicKey = PK.parseRequestOptionsFromJSON(loginOptionsJSON);

	let credential: Credential | null = null;
	try {
		credential = await navigator.credentials.get({
			publicKey,
			signal: autofillAbortController.signal
		});
	} catch {
		return { ok: false, message: 'Passkey sign-in cancelled.' };
	}
	if (!credential) {
		return { ok: false, message: 'No passkey selected.' };
	}

	const encoded = (credential as PublicKeyCredential & { toJSON: () => { id: string } }).toJSON();
	try {
		const verifyRes = await fetch('/api/auth/passkey/login/verify', {
			method: 'POST',
			credentials: 'include',
			headers: { 'content-type': 'application/json' },
			body: JSON.stringify({ credential: encoded })
		});
		if (!verifyRes.ok) {
			if (verifyRes.status === 404 && PK.signalUnknownCredential && publicKey.rpId) {
				await PK.signalUnknownCredential({
					rpId: publicKey.rpId,
					credentialId: encoded.id
				});
			}
			const detail = await verifyRes.json().catch(() => ({}));
			return { ok: false, message: detail.detail || 'Passkey could not be verified.' };
		}
		return { ok: true };
	} catch {
		return { ok: false, message: 'Network error during passkey verification.' };
	}
}
