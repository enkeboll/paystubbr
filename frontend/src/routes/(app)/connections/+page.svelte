<script lang="ts">
	import { gqlRequest } from '$lib/graphql/client';
	import { householdStore } from '$lib/stores/household.svelte';
	import { onMount } from 'svelte';

	interface SyncJob {
		id: string;
		status: string;
		mfaPromptHint: string | null;
		stubsDownloaded: number;
		w2sDownloaded: number;
		logMessages: string[];
		startedAt: string;
	}

	interface ProviderConnectionItem {
		id: string;
		employmentId: string;
		employerName: string;
		providerKey: string;
		displayLabel: string;
		authMode: string;
		syncScheduleCron: string | null;
		status: string;
		lastSyncedAt: string | null;
		lastError: string | null;
		recentJobs: SyncJob[];
	}

	let connections = $state<ProviderConnectionItem[]>([]);
	let providerKey = $state('RIPPLING');
	let employmentId = $state('');
	let displayLabel = $state('');
	let authMode = $state('CREDENTIALS_TOTP');
	let username = $state('');
	let password = $state('');
	let totpSecret = $state('');
	let creating = $state(false);
	let errorMsg = $state('');

	let ownEmployments = $derived(
		householdStore.persons.find((p) => p.accessRole === 'OWNER')?.person.employments ?? []
	);

	$effect(() => {
		if (!employmentId && ownEmployments.length > 0) {
			employmentId = ownEmployments[0].id;
		}
	});

	async function loadConnections() {
		const res = await gqlRequest<{ providerConnections: ProviderConnectionItem[] }>(
			`query ListConns {
				providerConnections {
					id employmentId employerName providerKey displayLabel authMode
					syncScheduleCron status lastSyncedAt lastError
					recentJobs { id status mfaPromptHint stubsDownloaded w2sDownloaded logMessages startedAt }
				}
			}`
		);
		connections = res.providerConnections;
	}

	onMount(loadConnections);

	async function handleCreate(e: SubmitEvent) {
		e.preventDefault();
		creating = true;
		errorMsg = '';
		try {
			await gqlRequest(
				`mutation CreateConn(
					$employmentId: String!, $providerKey: String!, $displayLabel: String!,
					$authMode: String!, $username: String, $password: String, $totpSecret: String
				) {
					createProviderConnection(
						employmentId: $employmentId, providerKey: $providerKey, displayLabel: $displayLabel,
						authMode: $authMode, username: $username, password: $password, totpSecret: $totpSecret
					) { id }
				}`,
				{
					employmentId,
					providerKey,
					displayLabel: displayLabel || `${providerKey} Sync`,
					authMode,
					username: username || null,
					password: password || null,
					totpSecret: totpSecret || null
				}
			);
			username = '';
			password = '';
			totpSecret = '';
			displayLabel = '';
			await loadConnections();
		} catch (err) {
			errorMsg = err instanceof Error ? err.message : 'Could not create connection.';
		} finally {
			creating = false;
		}
	}

	async function triggerSync(connectionId: string) {
		await gqlRequest(
			`mutation TriggerSync($connectionId: String!) {
				triggerProviderSync(connectionId: $connectionId) { id status }
			}`,
			{ connectionId }
		);
		await loadConnections();
	}

	async function removeConnection(connectionId: string) {
		await gqlRequest(
			`mutation DeleteConn($connectionId: String!) {
				deleteProviderConnection(connectionId: $connectionId)
			}`,
			{ connectionId }
		);
		await loadConnections();
	}
</script>

<svelte:head>
	<title>Payroll Portal Connections | Paystubr</title>
</svelte:head>

<div class="space-y-6">
	<div>
		<h1 class="text-2xl font-bold">Automated Payroll Portal Connectors</h1>
		<p class="text-sm opacity-75">
			Connect ADP, Rippling, and Sequoia via isolated Playwright Chromium sessions. Credentials and
			session cookies are envelope-encrypted (AES-256-GCM) and strictly private to your own login—never
			visible to shared accounts.
		</p>
	</div>

	<section
		aria-labelledby="new-conn-heading"
		class="rounded-xl border border-slate-500/20 bg-[var(--card-bg)] p-5"
	>
		<h2 id="new-conn-heading" class="text-base font-semibold">Add Provider Connection</h2>

		{#if ownEmployments.length === 0}
			<p class="mt-2 text-sm opacity-80">
				Create an Employment record first in <a href="/profile-sharing" class="underline text-sky-500">Profiles &amp; Sharing</a> to attach a payroll connector.
			</p>
		{:else}
			<form onsubmit={handleCreate} class="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
				<div class="flex flex-col gap-1">
					<label for="conn-provider" class="text-xs font-medium">Payroll Provider *</label>
					<select
						id="conn-provider"
						bind:value={providerKey}
						class="rounded-lg border border-slate-400/50 bg-[var(--card-bg)] px-3 py-2 text-sm"
					>
						<option value="RIPPLING">Rippling</option>
						<option value="SEQUOIA">Sequoia (Sequoia One / PX)</option>
						<option value="ADP">ADP (Workforce Now / MyADP)</option>
					</select>
				</div>

				<div class="flex flex-col gap-1">
					<label for="conn-emp" class="text-xs font-medium">Linked Employment *</label>
					<select
						id="conn-emp"
						bind:value={employmentId}
						required
						class="rounded-lg border border-slate-400/50 bg-[var(--card-bg)] px-3 py-2 text-sm"
					>
						{#each ownEmployments as emp}
							<option value={emp.id}>{emp.employerName}</option>
						{/each}
					</select>
				</div>

				<div class="flex flex-col gap-1">
					<label for="conn-mode" class="text-xs font-medium">Authentication Mode</label>
					<select
						id="conn-mode"
						bind:value={authMode}
						class="rounded-lg border border-slate-400/50 bg-[var(--card-bg)] px-3 py-2 text-sm"
					>
						<option value="CREDENTIALS_TOTP">Credentials + Optional TOTP Seed (Unattended)</option>
						<option value="CREDENTIALS_INTERACTIVE_MFA">Credentials + Live WebSocket SMS/MFA</option>
						<option value="SSO_SESSION">Enterprise SSO (Okta / Google Session)</option>
					</select>
				</div>

				<div class="flex flex-col gap-1">
					<label for="conn-label" class="text-xs font-medium">Display Label *</label>
					<input
						type="text"
						id="conn-label"
						bind:value={displayLabel}
						required
						class="rounded-lg border border-slate-400/50 bg-transparent px-3 py-2 text-sm"
					/>
				</div>

				<div class="flex flex-col gap-1">
					<label for="conn-user" class="text-xs font-medium">Portal Username / Email</label>
					<input
						type="text"
						id="conn-user"
						bind:value={username}
						autocomplete="username"
						autocorrect="off"
						autocapitalize="none"
						spellcheck="false"
						class="rounded-lg border border-slate-400/50 bg-transparent px-3 py-2 text-sm"
					/>
				</div>

				<div class="flex flex-col gap-1">
					<label for="conn-pass" class="text-xs font-medium">Portal Password</label>
					<input
						type="password"
						id="conn-pass"
						bind:value={password}
						autocomplete="new-password"
						class="rounded-lg border border-slate-400/50 bg-transparent px-3 py-2 text-sm"
					/>
				</div>

				{#if authMode === 'CREDENTIALS_TOTP'}
					<div class="flex flex-col gap-1 sm:col-span-2">
						<label for="conn-totp" class="text-xs font-medium">
							TOTP Base32 Secret (Optional — enables 100% unattended scheduled 2FA syncs)
						</label>
						<input
							type="password"
							id="conn-totp"
							bind:value={totpSecret}
							autocorrect="off"
							spellcheck="false"
							class="rounded-lg border border-slate-400/50 bg-transparent px-3 py-2 text-sm font-mono"
						/>
					</div>
				{/if}

				<div class="flex items-end">
					<button
						type="submit"
						disabled={creating}
						class="w-full rounded-lg bg-sky-600 px-4 py-2 text-sm font-semibold text-white hover:bg-sky-500"
					>
						{creating ? 'Encrypting…' : 'Save Connection'}
					</button>
				</div>
			</form>
		{/if}

		{#if errorMsg}
			<p role="alert" class="mt-3 text-xs text-red-500">{errorMsg}</p>
		{/if}
	</section>

	<section aria-labelledby="active-conns-heading" class="space-y-3">
		<h2 id="active-conns-heading" class="text-lg font-semibold">Configured Connections</h2>

		{#if connections.length === 0}
			<p class="text-sm opacity-75">No payroll connections configured yet.</p>
		{:else}
			<div class="grid gap-4 md:grid-cols-2">
				{#each connections as conn}
					<article class="rounded-xl border border-slate-500/20 bg-[var(--card-bg)] p-5 space-y-3">
						<div class="flex items-start justify-between">
							<div>
								<h3 class="font-bold">{conn.displayLabel}</h3>
								<p class="text-xs opacity-75">{conn.providerKey} &bull; {conn.employerName}</p>
							</div>
							<span class="rounded bg-slate-500/15 px-2.5 py-0.5 text-xs font-semibold">
								{conn.status}
							</span>
						</div>

						{#if conn.lastError}
							<p class="rounded bg-red-500/10 p-2 text-xs text-red-500">{conn.lastError}</p>
						{/if}

						{#if conn.recentJobs.length > 0}
							<div class="rounded-lg bg-slate-500/10 p-2.5 text-xs space-y-1">
								<div class="font-semibold">
									Latest Job: {conn.recentJobs[0].status} ({conn.recentJobs[0].stubsDownloaded} stubs,
									{conn.recentJobs[0].w2sDownloaded} W-2s)
								</div>
								{#each conn.recentJobs[0].logMessages as line}
									<div class="opacity-75 font-mono">{line}</div>
								{/each}
							</div>
						{/if}

						<div class="flex justify-between pt-2">
							<button
								type="button"
								onclick={() => removeConnection(conn.id)}
								class="text-xs text-red-500 hover:underline"
							>
								Remove
							</button>
							<button
								type="button"
								onclick={() => triggerSync(conn.id)}
								class="rounded-lg bg-sky-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-sky-500"
							>
								Sync Now
							</button>
						</div>
					</article>
				{/each}
			</div>
		{/if}
	</section>
</div>
