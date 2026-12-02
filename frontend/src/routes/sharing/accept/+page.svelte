<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { gqlRequest } from '$lib/graphql/client';

	let token = $state(page.url.searchParams.get('token') || '');
	let reciprocate = $state(true);
	let reciprocalScope = $state('FULL_READ');
	let submitting = $state(false);
	let errorMsg = $state('');

	async function handleAccept(e: SubmitEvent) {
		e.preventDefault();
		submitting = true;
		errorMsg = '';
		try {
			await gqlRequest(
				`mutation AcceptShare($token: String, $shareBackScope: String) {
					acceptAccountShareInvite(token: $token, shareBackScope: $shareBackScope)
				}`,
				{
					token: token.trim(),
					shareBackScope: reciprocate ? reciprocalScope : null
				}
			);
			await goto('/profile-sharing');
		} catch (err) {
			const msg = err instanceof Error ? err.message : 'Could not accept share.';
			if (msg.toLowerCase().includes('authentication')) {
				await goto(`/login?next=${encodeURIComponent(page.url.pathname + page.url.search)}`);
				return;
			}
			errorMsg = msg;
		} finally {
			submitting = false;
		}
	}
</script>

<svelte:head>
	<title>Accept Account Share | Paystubr</title>
</svelte:head>

<main class="mx-auto flex min-h-screen max-w-lg flex-col justify-center px-6 py-12">
	<div class="rounded-2xl border border-slate-500/25 bg-[var(--card-bg)] p-7 shadow-lg">
		<h1 class="text-2xl font-bold">Accept Household / Account Share</h1>
		<p class="mt-2 text-sm opacity-80">
			Linking lets you run combined compensation, tax, and benefits analytics. Either party can
			revoke access at any time, and payroll login credentials are never shared.
		</p>

		<form onsubmit={handleAccept} class="mt-6 space-y-5">
			<div class="flex flex-col gap-1">
				<label for="share-token" class="text-sm font-medium">Share Invitation Token *</label>
				<input
					type="text"
					id="share-token"
					name="token"
					bind:value={token}
					autocorrect="off"
					spellcheck="false"
					required
					class="rounded-lg border border-slate-400/50 bg-transparent px-3 py-2 text-sm font-mono"
				/>
			</div>

			<div class="flex items-center gap-2.5">
				<input type="checkbox" id="reciprocate-toggle" name="reciprocate" bind:checked={reciprocate} />
				<label for="reciprocate-toggle" class="text-sm font-medium">
					Also share my profile back in one click (recommended for partners/couples)
				</label>
			</div>

			{#if reciprocate}
				<fieldset class="space-y-2 rounded-xl border border-slate-500/25 p-4">
					<legend class="px-1 text-xs font-semibold uppercase tracking-wider opacity-75">
						Permission Scope Granted Back
					</legend>
					<div class="flex items-center gap-2">
						<input
							type="radio"
							id="scope-analytics"
							name="back_scope"
							value="ANALYTICS_READ"
							bind:group={reciprocalScope}
						/>
						<label for="scope-analytics" class="text-sm">
							Analytics Only (dashboards &amp; line items; raw PDFs hidden)
						</label>
					</div>
					<div class="flex items-center gap-2">
						<input
							type="radio"
							id="scope-full"
							name="back_scope"
							value="FULL_READ"
							bind:group={reciprocalScope}
						/>
						<label for="scope-full" class="text-sm">Full Read (includes viewing PDFs)</label>
					</div>
					<div class="flex items-center gap-2">
						<input
							type="radio"
							id="scope-collab"
							name="back_scope"
							value="COLLABORATOR"
							bind:group={reciprocalScope}
						/>
						<label for="scope-collab" class="text-sm">
							Collaborator (can also upload &amp; review forms on my behalf)
						</label>
					</div>
				</fieldset>
			{/if}

			{#if errorMsg}
				<p role="alert" class="text-sm text-red-500">{errorMsg}</p>
			{/if}

			<button
				type="submit"
				disabled={submitting}
				class="w-full rounded-lg bg-sky-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
			>
				{submitting
					? 'Linking accounts…'
					: reciprocate
						? 'Accept & Share My Profile Back'
						: 'Accept Share Only'}
			</button>
		</form>
	</div>
</main>
