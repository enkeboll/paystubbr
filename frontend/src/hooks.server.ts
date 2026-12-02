import { env } from '$env/dynamic/private';
import type { Handle } from '@sveltejs/kit';

const INTERNAL_GQL = env.INTERNAL_GRAPHQL_URL || 'http://127.0.0.1:8000/graphql';

export const handle: Handle = async ({ event, resolve }) => {
	const cookieHeader = event.request.headers.get('cookie') || '';
	event.locals.user = null;

	if (cookieHeader.includes('paystubr_session')) {
		try {
			const res = await fetch(INTERNAL_GQL, {
				method: 'POST',
				headers: {
					'content-type': 'application/json',
					cookie: cookieHeader
				},
				body: JSON.stringify({
					query: `query HookMe {
						me {
							id
							email
							isAdmin
							totpEnabled
							registrationMode
							profile { id displayName }
						}
					}`
				})
			});
			if (res.ok) {
				const json = await res.json();
				event.locals.user = json?.data?.me ?? null;
			}
		} catch {
			event.locals.user = null;
		}
	}

	const response = await resolve(event);
	response.headers.set('X-Content-Type-Options', 'nosniff');
	response.headers.set('Referrer-Policy', 'strict-origin-when-cross-origin');
	response.headers.set('Permissions-Policy', 'camera=(), geolocation=(), microphone=()');
	response.headers.set('Cross-Origin-Opener-Policy', 'same-origin-allow-popups');
	return response;
};
