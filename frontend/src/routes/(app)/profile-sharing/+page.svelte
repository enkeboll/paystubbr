<script lang="ts">
	import { invalidateAll } from '$app/navigation';
	import { canUsePasskeys, registerNewPasskey } from '$lib/auth/passkeys';
	import { gqlRequest } from '$lib/graphql/client';
	import { householdStore } from '$lib/stores/household.svelte';
	import { onMount } from 'svelte';

	interface ShareItem {
		id: string;
		ownerUserId: string;
		ownerEmail: string;
		ownerDisplayName: string;
		granteeUserId: string | null;
		granteeEmail: string | null;
		invitedEmail: string | null;
		scope: string;
		status: string;
		createdAt: string;
	}

	let shares = $state<ShareItem[]>([]);
	let shareScope = $state('FULL_READ');
	let shareEmail = $state('');
	let generatedShareUrl = $state('');
	let generatedSignupUrl = $state('');

	// Legal Name form
	let newLegalName = $state('');
	let newLegalKind = $state('MARRIED');
	let newLegalFrom = $state('');
	let newLegalTo = $state('');

	// Residence Period form
	let resCity = $state('');
	let resState = $state('');
	let resZip = $state('');
	let resFrom = $state('2022-01-01');

	// Employment form
	let empName = $state('');
	let empEin = $state('');
	let empTitle = $state('');
	let empFreq = $state('SEMIMONTHLY');
	let empStart = $state('2023-01-01');

	// Security
	let passkeySupported = $state(false);
	let passkeyStatus = $state('');
	let totpSecret = $state('');
	let totpCode = $state('');
	let totpMessage = $state('');

	let ownProfile = $derived(householdStore.persons.find((p) => p.accessRole === 'OWNER')?.person);

	async function loadShares() {
		const res = await gqlRequest<{ accountShares: ShareItem[] }>(`query LoadShares {
			accountShares {
				id ownerUserId ownerEmail ownerDisplayName granteeUserId granteeEmail invitedEmail scope status createdAt
			}
		}`);
		shares = res.accountShares;
	}

	onMount(async () => {
		passkeySupported = await canUsePasskeys();
		await loadShares();
	});

	async function createShareLink(e: SubmitEvent) {
		e.preventDefault();
		const res = await gqlRequest<{ createAccountShareInvite: { url: string } }>(
			`mutation CreateShare($scope: String!, $email: String) {
				createAccountShareInvite(scope: $scope, invitedEmail: $email) { id token url }
			}`,
			{ scope: shareScope, email: shareEmail || null }
		);
		generatedShareUrl = res.createAccountShareInvite.url;
		shareEmail = '';
		await loadShares();
	}

	async function createSignupLink() {
		const res = await gqlRequest<{ createSignupInvite: { url: string } }>(
			`mutation CreateSignup { createSignupInvite { url } }`
		);
		generatedSignupUrl = res.createSignupInvite.url;
	}

	async function revokeShare(shareId: string) {
		await gqlRequest(`mutation Revoke($id: String!) { revokeAccountShare(shareId: $id) }`, {
			id: shareId
		});
		await invalidateAll();
		await loadShares();
	}

	async function addLegalName(e: SubmitEvent) {
		e.preventDefault();
		if (!ownProfile) return;
		await gqlRequest(
			`mutation AddLN($pid: String!, $name: String!, $kind: String!, $from: Date, $to: Date) {
				addLegalName(personId: $pid, fullName: $name, kind: $kind, effectiveFrom: $from, effectiveTo: $to) { id }
			}`,
			{
				pid: ownProfile.id,
				name: newLegalName,
				kind: newLegalKind,
				from: newLegalFrom || null,
				to: newLegalTo || null
			}
		);
		newLegalName = '';
		newLegalFrom = '';
		newLegalTo = '';
		await invalidateAll();
	}

	async function addResidence(e: SubmitEvent) {
		e.preventDefault();
		if (!ownProfile) return;
		await gqlRequest(
			`mutation AddRes($pid: String!, $city: String!, $state: String!, $zip: String, $from: Date!) {
				addResidencePeriod(personId: $pid, city: $city, stateCode: $state, postalCode: $zip, effectiveFrom: $from) { id }
			}`,
			{
				pid: ownProfile.id,
				city: resCity,
				state: resState,
				zip: resZip || null,
				from: resFrom
			}
		);
		resCity = '';
		resState = '';
		resZip = '';
		await invalidateAll();
	}

	async function addEmployment(e: SubmitEvent) {
		e.preventDefault();
		if (!ownProfile) return;
		await gqlRequest(
			`mutation AddEmp($pid: String!, $name: String!, $ein: String, $title: String, $freq: String!, $start: Date!) {
				upsertEmployment(personId: $pid, employerName: $name, employerEin: $ein, jobTitle: $title, payFrequency: $freq, startDate: $start) { id }
			}`,
			{
				pid: ownProfile.id,
				name: empName,
				ein: empEin || null,
				title: empTitle || null,
				freq: empFreq,
				start: empStart
			}
		);
		empName = '';
		empEin = '';
		empTitle = '';
		await invalidateAll();
	}

	async function handleAddPasskey() {
		const res = await registerNewPasskey('My Device Passkey', false);
		passkeyStatus = res.message;
	}

	async function startTotp() {
		const res = await gqlRequest<{ beginTotpEnrollment: { secret: string } }>(
			`mutation BeginTotp { beginTotpEnrollment { secret otpauthUri } }`
		);
		totpSecret = res.beginTotpEnrollment.secret;
	}

	async function verifyTotp(e: SubmitEvent) {
		e.preventDefault();
		await gqlRequest(`mutation ConfirmTotp($code: String!) { confirmTotpEnrollmentCode(code: $code) }`, {
			code: totpCode
		});
		totpSecret = '';
		totpCode = '';
		totpMessage = 'Two-factor authentication enabled.';
	}
</script>

<svelte:head>
	<title>Profile, Legal Names &amp; Household Sharing | Paystubr</title>
</svelte:head>

<div class="space-y-8">
	<h1 class="text-2xl font-bold">Profile, Legal Name Timeline &amp; Account Sharing</h1>

	<!-- 1. Account Sharing -->
	<section
		aria-labelledby="sharing-heading"
		class="rounded-xl border border-slate-500/20 bg-[var(--card-bg)] p-5 space-y-4"
	>
		<div class="flex flex-wrap items-center justify-between gap-3">
			<div>
				<h2 id="sharing-heading" class="text-lg font-semibold">
					Multi-Account Household Linking &amp; Revocable Sharing
				</h2>
				<p class="text-xs opacity-75">
					Generate a signed share link for another Paystubr account. Either party can revoke access
					instantly at any time.
				</p>
			</div>
			<button
				type="button"
				onclick={createSignupLink}
				class="rounded-lg border border-slate-400/50 px-3 py-1.5 text-xs font-medium hover:bg-slate-500/10"
			>
				Generate Account Registration Invite Link
			</button>
		</div>

		{#if generatedSignupUrl}
			<div class="rounded-lg bg-sky-500/10 p-3 text-xs font-mono break-all">
				Registration Invite URL: {generatedSignupUrl}
			</div>
		{/if}

		<form onsubmit={createShareLink} class="flex flex-wrap items-end gap-4">
			<div class="flex flex-col gap-1">
				<label for="share-scope" class="text-xs font-medium">Permission Scope</label>
				<select
					id="share-scope"
					bind:value={shareScope}
					class="rounded-lg border border-slate-400/50 bg-[var(--card-bg)] px-3 py-2 text-sm"
				>
					<option value="ANALYTICS_READ">Analytics Read (Charts &amp; Totals Only)</option>
					<option value="FULL_READ">Full Read (Includes PDFs)</option>
					<option value="COLLABORATOR">Collaborator (Can Also Upload &amp; Review Forms)</option>
				</select>
			</div>

			<div class="flex flex-1 flex-col gap-1">
				<label for="share-email" class="text-xs font-medium">
					Recipient Account Email (optional lock)
				</label>
				<input
					type="email"
					id="share-email"
					bind:value={shareEmail}
					inputmode="email"
					autocorrect="off"
					spellcheck="false"
					class="rounded-lg border border-slate-400/50 bg-transparent px-3 py-2 text-sm"
				/>
			</div>

			<button
				type="submit"
				class="rounded-lg bg-sky-600 px-4 py-2 text-sm font-semibold text-white hover:bg-sky-500"
			>
				Create Share Invite Link
			</button>
		</form>

		{#if generatedShareUrl}
			<div class="rounded-lg bg-emerald-500/10 p-3 text-xs font-mono break-all">
				Send this link to your partner/recipient: <strong>{generatedShareUrl}</strong>
			</div>
		{/if}

		{#if shares.length > 0}
			<ul class="divide-y divide-slate-500/20 text-sm">
				{#each shares as s}
					<li class="flex flex-wrap items-center justify-between gap-2 py-2.5">
						<div>
							<span class="font-medium">{s.ownerDisplayName} ({s.ownerEmail})</span>
							&rarr;
							<span>{s.granteeEmail || s.invitedEmail || 'Pending link recipient'}</span>
							<span class="ml-2 rounded bg-slate-500/15 px-2 py-0.5 text-xs font-mono">
								{s.scope} &bull; {s.status}
							</span>
						</div>
						{#if s.status !== 'REVOKED'}
							<button
								type="button"
								onclick={() => revokeShare(s.id)}
								class="rounded border border-red-500/40 px-2.5 py-1 text-xs font-semibold text-red-500 hover:bg-red-500/10"
							>
								Revoke Access
							</button>
						{/if}
					</li>
				{/each}
			</ul>
		{/if}
	</section>

	<!-- 2. Employments -->
	{#if ownProfile}
		<section
			aria-labelledby="emp-heading"
			class="rounded-xl border border-slate-500/20 bg-[var(--card-bg)] p-5 space-y-4"
		>
			<h2 id="emp-heading" class="text-lg font-semibold">Employments &amp; Jobs</h2>
			<ul class="divide-y divide-slate-500/20 text-sm">
				{#each ownProfile.employments as emp}
					<li class="py-2 flex flex-wrap justify-between">
						<span>
							<strong>{emp.employerName}</strong>
							{#if emp.jobTitle}&bull; {emp.jobTitle}{/if}
							({emp.payFrequency})
						</span>
						<span class="text-xs opacity-70">
							{emp.startDate} &rarr; {emp.endDate || 'Present'}
							{#if emp.employerEin} | EIN {emp.employerEin}{/if}
						</span>
					</li>
				{/each}
			</ul>

			<form onsubmit={addEmployment} class="grid gap-3 sm:grid-cols-5">
				<div class="flex flex-col gap-1">
					<label for="emp-name" class="text-xs font-medium">Employer Name *</label>
					<input id="emp-name" type="text" bind:value={empName} required class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm" />
				</div>
				<div class="flex flex-col gap-1">
					<label for="emp-ein" class="text-xs font-medium">EIN (XX-XXXXXXX)</label>
					<input id="emp-ein" type="text" bind:value={empEin} class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm font-mono" />
				</div>
				<div class="flex flex-col gap-1">
					<label for="emp-title" class="text-xs font-medium">Job Title</label>
					<input id="emp-title" type="text" bind:value={empTitle} class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm" />
				</div>
				<div class="flex flex-col gap-1">
					<label for="emp-start" class="text-xs font-medium">Start Date *</label>
					<input id="emp-start" type="date" bind:value={empStart} required class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm" />
				</div>
				<div class="flex items-end">
					<button type="submit" class="w-full rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-semibold text-white hover:bg-sky-500">
						Add Job
					</button>
				</div>
			</form>
		</section>

		<!-- 3. Legal Names History -->
		<section
			aria-labelledby="names-heading"
			class="rounded-xl border border-slate-500/20 bg-[var(--card-bg)] p-5 space-y-4"
		>
			<div>
				<h2 id="names-heading" class="text-lg font-semibold">Legal Name Timeline</h2>
				<p class="text-xs opacity-75">
					Tracks maiden/birth, married, court-ordered, and preferred names (including a 90-day
					payroll lag grace window) so historical paystubs and W-2s validate cleanly.
				</p>
			</div>

			<ul class="divide-y divide-slate-500/20 text-sm">
				{#each ownProfile.legalNames as ln}
					<li class="py-2 flex justify-between">
						<span><strong>{ln.fullName}</strong> ({ln.kind})</span>
						<span class="text-xs opacity-70">
							{ln.effectiveFrom || 'Any'} &rarr; {ln.effectiveTo || 'Present'} (+{ln.graceDays}d grace)
						</span>
					</li>
				{/each}
			</ul>

			<form onsubmit={addLegalName} class="grid gap-3 sm:grid-cols-5">
				<div class="flex flex-col gap-1 sm:col-span-2">
					<label for="ln-full" class="text-xs font-medium">Full Legal Name *</label>
					<input id="ln-full" type="text" bind:value={newLegalName} required class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm" />
				</div>
				<div class="flex flex-col gap-1">
					<label for="ln-kind" class="text-xs font-medium">Type</label>
					<select id="ln-kind" bind:value={newLegalKind} class="rounded border border-slate-400/50 bg-[var(--card-bg)] px-2.5 py-1.5 text-sm">
						<option value="BIRTH">Birth / Maiden</option>
						<option value="MARRIED">Married</option>
						<option value="COURT_ORDERED">Court-Ordered</option>
						<option value="ALIAS">Preferred Alias</option>
					</select>
				</div>
				<div class="flex flex-col gap-1">
					<label for="ln-to" class="text-xs font-medium">Effective Until (optional)</label>
					<input id="ln-to" type="date" bind:value={newLegalTo} class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm" />
				</div>
				<div class="flex items-end">
					<button type="submit" class="w-full rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-semibold text-white hover:bg-sky-500">
						Add Legal Name
					</button>
				</div>
			</form>
		</section>

		<!-- 4. Residence City / COL Timeline -->
		<section
			aria-labelledby="res-heading"
			class="rounded-xl border border-slate-500/20 bg-[var(--card-bg)] p-5 space-y-4"
		>
			<div>
				<h2 id="res-heading" class="text-lg font-semibold">Residence Timeline (Cost-of-Living Mapping)</h2>
				<p class="text-xs opacity-75">
					Maps pay periods to BEA Regional Price Parity (RPP) Metropolitan Statistical Areas.
				</p>
			</div>

			<ul class="divide-y divide-slate-500/20 text-sm">
				{#each ownProfile.residencePeriods as rp}
					<li class="py-2 flex justify-between">
						<span><strong>{rp.city}, {rp.stateCode}</strong> &mdash; {rp.msaName}</span>
						<span class="text-xs opacity-70">{rp.effectiveFrom} &rarr; {rp.effectiveTo || 'Present'}</span>
					</li>
				{/each}
			</ul>

			<form onsubmit={addResidence} class="grid gap-3 sm:grid-cols-5">
				<div class="flex flex-col gap-1">
					<label for="res-city" class="text-xs font-medium">City *</label>
					<input id="res-city" type="text" bind:value={resCity} autocomplete="address-level2" required class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm" />
				</div>
				<div class="flex flex-col gap-1">
					<label for="res-state" class="text-xs font-medium">State (2-letter) *</label>
					<input id="res-state" type="text" maxlength={2} bind:value={resState} autocomplete="address-level1" required class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm uppercase" />
				</div>
				<div class="flex flex-col gap-1">
					<label for="res-zip" class="text-xs font-medium">ZIP Code</label>
					<input id="res-zip" type="text" inputmode="numeric" autocomplete="postal-code" bind:value={resZip} class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm" />
				</div>
				<div class="flex flex-col gap-1">
					<label for="res-from" class="text-xs font-medium">Moved In *</label>
					<input id="res-from" type="date" bind:value={resFrom} required class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm" />
				</div>
				<div class="flex items-end">
					<button type="submit" class="w-full rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-semibold text-white hover:bg-sky-500">
						Add City
					</button>
				</div>
			</form>
		</section>
	{/if}

	<!-- 5. Passkeys & TOTP Security -->
	<section
		aria-labelledby="security-heading"
		class="rounded-xl border border-slate-500/20 bg-[var(--card-bg)] p-5 space-y-4"
	>
		<h2 id="security-heading" class="text-lg font-semibold">Account Security (Passkeys &amp; TOTP 2FA)</h2>
		<div class="flex flex-wrap items-center gap-4">
			<button
				type="button"
				disabled={!passkeySupported}
				onclick={handleAddPasskey}
				class="rounded-lg border border-slate-400/50 px-4 py-2 text-xs font-semibold hover:bg-slate-500/10 disabled:opacity-50"
			>
				+ Register a Passkey on This Device
			</button>

			<button
				type="button"
				onclick={startTotp}
				class="rounded-lg border border-slate-400/50 px-4 py-2 text-xs font-semibold hover:bg-slate-500/10"
			>
				Configure Authenticator App (TOTP)
			</button>
		</div>

		{#if passkeyStatus}
			<p class="text-xs text-sky-600 dark:text-sky-400">{passkeyStatus}</p>
		{/if}

		{#if totpSecret}
			<form onsubmit={verifyTotp} class="flex flex-wrap items-end gap-3 pt-2">
				<div class="text-xs font-mono">Secret: <strong>{totpSecret}</strong></div>
				<div class="flex flex-col gap-1">
					<label for="totp-verify" class="text-xs font-medium">Enter 6-digit code *</label>
					<input
						id="totp-verify"
						type="text"
						inputmode="numeric"
						autocomplete="one-time-code"
						bind:value={totpCode}
						required
						class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1 text-sm font-mono"
					/>
				</div>
				<button type="submit" class="rounded bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white">
					Activate 2FA
				</button>
			</form>
		{/if}
		{#if totpMessage}
			<p class="text-xs text-emerald-600 dark:text-emerald-400">{totpMessage}</p>
		{/if}
	</section>
</div>
