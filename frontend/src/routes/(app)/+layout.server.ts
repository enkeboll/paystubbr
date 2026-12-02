import { env } from '$env/dynamic/private';
import { redirect } from '@sveltejs/kit';
import type { LayoutServerLoad } from './$types';

const INTERNAL_GQL = env.INTERNAL_GRAPHQL_URL || 'http://127.0.0.1:8000/graphql';

export const load: LayoutServerLoad = async ({ locals, request }) => {
	if (!locals.user) {
		redirect(302, '/login');
	}

	const cookieHeader = request.headers.get('cookie') || '';
	const res = await fetch(INTERNAL_GQL, {
		method: 'POST',
		headers: {
			'content-type': 'application/json',
			cookie: cookieHeader
		},
		body: JSON.stringify({
			query: `query AppShellBootstrap {
				accessiblePersons {
					accessRole
					shareId
					person {
						id
						userId
						displayName
						defaultColMsaCode
						legalNames { id fullName kind effectiveFrom effectiveTo graceDays }
						residencePeriods { id city stateCode postalCode msaCode msaName effectiveFrom effectiveTo }
						employments { id personId employerName employerEin jobTitle payFrequency workCity workState startDate endDate }
					}
				}
			}`
		})
	});

	const payload = await res.json().catch(() => ({}));
	return {
		user: locals.user,
		accessiblePersons: payload?.data?.accessiblePersons ?? []
	};
};
