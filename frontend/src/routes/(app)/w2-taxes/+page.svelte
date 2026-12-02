<script lang="ts">
	import { invalidateAll } from '$app/navigation';
	import { formatCents, gqlRequest } from '$lib/graphql/client';
	import { householdStore } from '$lib/stores/household.svelte';

	interface W2Item {
		id: string;
		personId: string;
		employmentId: string;
		taxYear: number;
		employerName: string;
		employerEin: string | null;
		box1WagesCents: number;
		box2FedTaxCents: number;
		box3SsWagesCents: number;
		box4SsTaxCents: number;
		box5MedicareWagesCents: number;
		box6MedicareTaxCents: number;
		auditStatus: string;
		auditSummary: { message?: string; imputedMonths?: number; deltaCents?: number };
	}

	interface SettlementItem {
		id: string;
		personId: string;
		taxYear: number;
		filingStatus: string;
		federalSettlementCents: number;
		stateSettlementCents: number;
		localSettlementCents: number;
		notes: string | null;
	}

	let w2s = $state<W2Item[]>([]);
	let settlements = $state<SettlementItem[]>([]);

	let w2Dialog: HTMLDialogElement | undefined = $state();
	let w2PersonId = $state('');
	let w2EmploymentId = $state('');
	let w2TaxYear = $state(new Date().getFullYear() - 1);
	let box1 = $state('0.00');
	let box2 = $state('0.00');
	let box3 = $state('0.00');
	let box4 = $state('0.00');
	let box5 = $state('0.00');
	let box6 = $state('0.00');
	let box12D = $state('0.00');
	let box12DD = $state('0.00');
	let box12W = $state('0.00');
	let box12AA = $state('0.00');
	let stateCode = $state('CA');
	let stateTax = $state('0.00');
	let savingW2 = $state(false);

	// 1040 Tax Settlement State
	let stPersonId = $state('');
	let stYear = $state(new Date().getFullYear() - 1);
	let stFilingStatus = $state('SINGLE');
	let stPartnerPersonId = $state('');
	let stFedDollars = $state('0.00');
	let stStateDollars = $state('0.00');
	let stNotes = $state('');
	let savingSettlement = $state(false);

	let writablePersons = $derived(
		householdStore.persons.filter(
			(p) => p.accessRole === 'OWNER' || p.accessRole === 'COLLABORATOR'
		)
	);

	let selectedPersonEmployments = $derived(
		householdStore.persons.find((p) => p.person.id === w2PersonId)?.person.employments ?? []
	);

	$effect(() => {
		if (!w2PersonId && householdStore.primaryWritablePersonId) {
			w2PersonId = householdStore.primaryWritablePersonId;
			stPersonId = householdStore.primaryWritablePersonId;
		}
		if (!w2EmploymentId && selectedPersonEmployments.length > 0) {
			w2EmploymentId = selectedPersonEmployments[0].id;
		}
	});

	async function loadData() {
		if (householdStore.selectedIds.length === 0) return;
		const res = await gqlRequest<{
			w2Forms: W2Item[];
			taxYearSettlements: SettlementItem[];
		}>(
			`query W2AndTaxes($personIds: [String!]) {
				w2Forms(personIds: $personIds) {
					id personId employmentId taxYear employerName employerEin
					box1WagesCents box2FedTaxCents box3SsWagesCents box4SsTaxCents
					box5MedicareWagesCents box6MedicareTaxCents auditStatus auditSummary
				}
				taxYearSettlements(personIds: $personIds) {
					id personId taxYear filingStatus federalSettlementCents stateSettlementCents localSettlementCents notes
				}
			}`,
			{ personIds: householdStore.selectedIds }
		);
		w2s = res.w2Forms;
		settlements = res.taxYearSettlements;
	}

	$effect(() => {
		const _ids = householdStore.selectedIds.join(',');
		void _ids;
		loadData();
	});

	function toCents(dollars: string): number {
		const val = parseFloat(dollars || '0');
		return Number.isNaN(val) ? 0 : Math.round(val * 100);
	}

	async function submitManualW2(e: SubmitEvent) {
		e.preventDefault();
		if (!w2PersonId || !w2EmploymentId) return;
		savingW2 = true;
		const box12Items = [
			{ code: 'D', amountCents: toCents(box12D) },
			{ code: 'DD', amountCents: toCents(box12DD) },
			{ code: 'W', amountCents: toCents(box12W) },
			{ code: 'AA', amountCents: toCents(box12AA) }
		].filter((x) => x.amountCents > 0);

		const stateItems =
			toCents(stateTax) > 0
				? [
						{
							state: stateCode,
							stateWagesCents: toCents(box1),
							stateTaxCents: toCents(stateTax),
							localWagesCents: 0,
							localTaxCents: 0
						}
					]
				: [];

		try {
			await gqlRequest(
				`mutation SaveManualW2(
					$personId: String!, $employmentId: String!, $taxYear: Int!,
					$b1: Int!, $b2: Int!, $b3: Int!, $b4: Int!, $b5: Int!, $b6: Int!,
					$b12: [Box12Input!], $states: [StateW2Input!]
				) {
					upsertManualW2(
						personId: $personId, employmentId: $employmentId, taxYear: $taxYear,
						box1WagesCents: $b1, box2FedTaxCents: $b2, box3SsWagesCents: $b3,
						box4SsTaxCents: $b4, box5MedicareWagesCents: $b5, box6MedicareTaxCents: $b6,
						box12Items: $b12, stateLocalItems: $states
					) { id auditStatus }
				}`,
				{
					personId: w2PersonId,
					employmentId: w2EmploymentId,
					taxYear: Number(w2TaxYear),
					b1: toCents(box1),
					b2: toCents(box2),
					b3: toCents(box3),
					b4: toCents(box4),
					b5: toCents(box5),
					b6: toCents(box6),
					b12: box12Items,
					states: stateItems
				}
			);
			w2Dialog?.close();
			await invalidateAll();
			await loadData();
		} finally {
			savingW2 = false;
		}
	}

	async function submitSettlement(e: SubmitEvent) {
		e.preventDefault();
		savingSettlement = true;
		try {
			await gqlRequest(
				`mutation SaveSettlement(
					$personId: String!, $taxYear: Int!, $filingStatus: String!,
					$partnerId: String, $fed: Int!, $state: Int!, $notes: String
				) {
					upsertTaxYearSettlement(
						personId: $personId, taxYear: $taxYear, filingStatus: $filingStatus,
						partnerPersonId: $partnerId, federalSettlementCents: $fed,
						stateSettlementCents: $state, notes: $notes
					) { id }
				}`,
				{
					personId: stPersonId,
					taxYear: Number(stYear),
					filingStatus: stFilingStatus,
					partnerId: stPartnerPersonId || null,
					fed: toCents(stFedDollars),
					state: toCents(stStateDollars),
					notes: stNotes || null
				}
			);
			await loadData();
		} finally {
			savingSettlement = false;
		}
	}
</script>

<svelte:head>
	<title>W-2 Imputation &amp; 1040 Tax Settlements | Paystubr</title>
</svelte:head>

<div class="space-y-8">
	<div class="flex flex-wrap items-center justify-between gap-4">
		<div>
			<h1 class="text-2xl font-bold">Year-End W-2 Imputation &amp; 1040 Tax Settlements</h1>
			<p class="text-sm opacity-75">
				Upload W-2 PDFs on the Paystubs page or enter W-2 boxes manually to impute missing months
				and audit full-year paystubs.
			</p>
		</div>
		<button
			type="button"
			onclick={() => w2Dialog?.showModal()}
			class="rounded-lg bg-sky-600 px-4 py-2 text-sm font-semibold text-white hover:bg-sky-500"
		>
			+ Enter Manual W-2
		</button>
	</div>

	<section aria-labelledby="w2-list-heading" class="space-y-3">
		<h2 id="w2-list-heading" class="text-lg font-semibold">Recorded Forms W-2 &amp; Audit Status</h2>

		{#if w2s.length === 0}
			<div class="rounded-xl border border-dashed border-slate-500/30 p-6 text-sm opacity-75">
				No Forms W-2 recorded yet. Add an employment in Profiles &amp; Sharing first or upload a W-2
				PDF directly.
			</div>
		{:else}
			<div class="grid gap-4 md:grid-cols-2">
				{#each w2s as w}
					<article class="rounded-xl border border-slate-500/20 bg-[var(--card-bg)] p-5 space-y-3">
						<div class="flex items-start justify-between gap-2">
							<div>
								<h3 class="font-bold">{w.taxYear} &mdash; {w.employerName}</h3>
								{#if w.employerEin}
									<p class="text-xs opacity-65">EIN {w.employerEin}</p>
								{/if}
							</div>
							<span
								class="rounded-md px-2.5 py-1 text-xs font-semibold {w.auditStatus ===
								'DISCREPANCY_ALERT'
									? 'bg-red-500/15 text-red-600 dark:text-red-400'
									: w.auditStatus === 'RECONCILED'
										? 'bg-emerald-500/15 text-emerald-600 dark:text-emerald-400'
										: 'bg-sky-500/15 text-sky-600 dark:text-sky-400'}"
							>
								{w.auditStatus}
							</span>
						</div>

						<dl class="grid grid-cols-2 gap-2 text-xs">
							<div>
								<dt class="opacity-70">Box 1 Taxable Wages</dt>
								<dd class="font-mono font-semibold">{formatCents(w.box1WagesCents)}</dd>
							</div>
							<div>
								<dt class="opacity-70">Box 5 Medicare Wages</dt>
								<dd class="font-mono font-semibold">{formatCents(w.box5MedicareWagesCents)}</dd>
							</div>
							<div>
								<dt class="opacity-70">Box 2 Federal Tax WH</dt>
								<dd class="font-mono">{formatCents(w.box2FedTaxCents)}</dd>
							</div>
							<div>
								<dt class="opacity-70">FICA (Box 4 + Box 6)</dt>
								<dd class="font-mono">{formatCents(w.box4SsTaxCents + w.box6MedicareTaxCents)}</dd>
							</div>
						</dl>

						{#if w.auditSummary?.message}
							<p class="rounded-lg bg-slate-500/10 p-2.5 text-xs">{w.auditSummary.message}</p>
						{/if}
					</article>
				{/each}
			</div>
		{/if}
	</section>

	<section
		aria-labelledby="settlement-heading"
		class="rounded-xl border border-slate-500/20 bg-[var(--card-bg)] p-5"
	>
		<h2 id="settlement-heading" class="text-lg font-semibold">
			Annual Form 1040 / State Tax Settlement Adjustment
		</h2>
		<p class="mt-1 text-xs opacity-75">
			Enter negative values for tax refunds received (e.g. <code>-3200.00</code>) or positive values
			for extra tax paid at filing (e.g. <code>4500.00</code>) to compute your True Settled Effective
			Tax Rate.
		</p>

		<form onsubmit={submitSettlement} class="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
			<div class="flex flex-col gap-1">
				<label for="st-year" class="text-xs font-medium">Tax Year *</label>
				<input
					type="text"
					id="st-year"
					name="tax_year"
					inputmode="numeric"
					bind:value={stYear}
					required
					class="rounded-lg border border-slate-400/50 bg-transparent px-3 py-2 text-sm"
				/>
			</div>

			<div class="flex flex-col gap-1">
				<label for="st-status" class="text-xs font-medium">Filing Status</label>
				<select
					id="st-status"
					name="filing_status"
					bind:value={stFilingStatus}
					class="rounded-lg border border-slate-400/50 bg-[var(--card-bg)] px-3 py-2 text-sm"
				>
					<option value="SINGLE">Single</option>
					<option value="MARRIED_FILING_JOINTLY">Married Filing Jointly</option>
					<option value="MARRIED_FILING_SEPARATELY">Married Filing Separately</option>
					<option value="HEAD_OF_HOUSEHOLD">Head of Household</option>
				</select>
			</div>

			<div class="flex flex-col gap-1">
				<label for="st-fed" class="text-xs font-medium">Federal Owed (+) / Refund (-) $</label>
				<input
					type="text"
					id="st-fed"
					name="fed_settlement"
					bind:value={stFedDollars}
					class="rounded-lg border border-slate-400/50 bg-transparent px-3 py-2 text-sm font-mono"
				/>
			</div>

			<div class="flex flex-col gap-1">
				<label for="st-state" class="text-xs font-medium">State Owed (+) / Refund (-) $</label>
				<input
					type="text"
					id="st-state"
					name="state_settlement"
					bind:value={stStateDollars}
					class="rounded-lg border border-slate-400/50 bg-transparent px-3 py-2 text-sm font-mono"
				/>
			</div>

			<div class="flex items-end">
				<button
					type="submit"
					disabled={savingSettlement}
					class="w-full rounded-lg bg-sky-600 px-4 py-2 text-sm font-semibold text-white hover:bg-sky-500"
				>
					{savingSettlement ? 'Saving…' : 'Save 1040 Settlement'}
				</button>
			</div>

			{#if stFilingStatus === 'MARRIED_FILING_JOINTLY' && householdStore.persons.length > 1}
				<div class="flex flex-col gap-1 sm:col-span-2">
					<label for="st-partner" class="text-xs font-medium">
						Joint Filing Linked Partner (deduplicates combined household tax views)
					</label>
					<select
						id="st-partner"
						bind:value={stPartnerPersonId}
						class="rounded-lg border border-slate-400/50 bg-[var(--card-bg)] px-3 py-2 text-sm"
					>
						<option value="">None selected</option>
						{#each householdStore.persons.filter((p) => p.person.id !== stPersonId) as partner}
							<option value={partner.person.id}>{partner.person.displayName}</option>
						{/each}
					</select>
				</div>
			{/if}

			<div class="flex flex-col gap-1 sm:col-span-3">
				<label for="st-notes" class="text-xs font-medium">Notes (optional)</label>
				<input
					type="text"
					id="st-notes"
					bind:value={stNotes}
					class="rounded-lg border border-slate-400/50 bg-transparent px-3 py-2 text-sm"
				/>
			</div>
		</form>

		{#if settlements.length > 0}
			<ul class="mt-4 divide-y divide-slate-500/20 text-xs">
				{#each settlements as st}
					<li class="flex flex-wrap items-center justify-between py-2">
						<span>
							<strong>{st.taxYear}</strong> ({st.filingStatus.replaceAll('_', ' ')})
						</span>
						<span class="font-mono">
							Fed: {formatCents(st.federalSettlementCents)} | State: {formatCents(
								st.stateSettlementCents
							)}
						</span>
					</li>
				{/each}
			</ul>
		{/if}
	</section>
</div>

<dialog
	bind:this={w2Dialog}
	aria-labelledby="manual-w2-title"
	onclose={() => {
		if (w2Dialog) w2Dialog.returnValue = '';
	}}
>
	<h1 id="manual-w2-title" class="text-lg font-bold">Enter Manual IRS Form W-2</h1>
	{#if selectedPersonEmployments.length === 0}
		<p class="mt-3 text-sm">
			Please add an Employment record first in <a href="/profile-sharing" class="underline text-sky-500">Profiles &amp; Sharing</a>.
		</p>
		<div class="mt-4 flex justify-end">
			<button
				type="button"
				onclick={() => w2Dialog?.close()}
				class="rounded-lg border border-slate-400/40 px-4 py-2 text-xs"
			>
				Close
			</button>
		</div>
	{:else}
		<form onsubmit={submitManualW2} class="mt-4 space-y-4">
			<div class="grid gap-3 sm:grid-cols-3">
				<div class="flex flex-col gap-1">
					<label for="w2-person" class="text-xs font-medium">Person</label>
					<select
						id="w2-person"
						bind:value={w2PersonId}
						class="rounded border border-slate-400/50 bg-[var(--card-bg)] px-2.5 py-1.5 text-sm"
					>
						{#each writablePersons as wp}
							<option value={wp.person.id}>{wp.person.displayName}</option>
						{/each}
					</select>
				</div>
				<div class="flex flex-col gap-1">
					<label for="w2-emp" class="text-xs font-medium">Employer *</label>
					<select
						id="w2-emp"
						bind:value={w2EmploymentId}
						required
						class="rounded border border-slate-400/50 bg-[var(--card-bg)] px-2.5 py-1.5 text-sm"
					>
						{#each selectedPersonEmployments as emp}
							<option value={emp.id}>{emp.employerName}</option>
						{/each}
					</select>
				</div>
				<div class="flex flex-col gap-1">
					<label for="w2-year" class="text-xs font-medium">Tax Year *</label>
					<input
						type="text"
						id="w2-year"
						inputmode="numeric"
						bind:value={w2TaxYear}
						required
						class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm"
					/>
				</div>
			</div>

			<div class="grid gap-3 sm:grid-cols-3">
				<div class="flex flex-col gap-1">
					<label for="w2-b1" class="text-xs font-medium">Box 1 Wages ($)</label>
					<input id="w2-b1" type="text" inputmode="decimal" bind:value={box1} class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm font-mono" />
				</div>
				<div class="flex flex-col gap-1">
					<label for="w2-b2" class="text-xs font-medium">Box 2 Federal Tax WH ($)</label>
					<input id="w2-b2" type="text" inputmode="decimal" bind:value={box2} class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm font-mono" />
				</div>
				<div class="flex flex-col gap-1">
					<label for="w2-b3" class="text-xs font-medium">Box 3 SS Wages ($)</label>
					<input id="w2-b3" type="text" inputmode="decimal" bind:value={box3} class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm font-mono" />
				</div>
				<div class="flex flex-col gap-1">
					<label for="w2-b4" class="text-xs font-medium">Box 4 SS Tax WH ($)</label>
					<input id="w2-b4" type="text" inputmode="decimal" bind:value={box4} class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm font-mono" />
				</div>
				<div class="flex flex-col gap-1">
					<label for="w2-b5" class="text-xs font-medium">Box 5 Medicare Wages ($)</label>
					<input id="w2-b5" type="text" inputmode="decimal" bind:value={box5} class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm font-mono" />
				</div>
				<div class="flex flex-col gap-1">
					<label for="w2-b6" class="text-xs font-medium">Box 6 Medicare Tax WH ($)</label>
					<input id="w2-b6" type="text" inputmode="decimal" bind:value={box6} class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm font-mono" />
				</div>
			</div>

			<div class="grid gap-3 sm:grid-cols-3">
				<div class="flex flex-col gap-1">
					<label for="w2-12d" class="text-xs font-medium">Box 12D Pre-Tax 401(k) ($)</label>
					<input id="w2-12d" type="text" inputmode="decimal" bind:value={box12D} class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm font-mono" />
				</div>
				<div class="flex flex-col gap-1">
					<label for="w2-12dd" class="text-xs font-medium">Box 12DD Employer Health ($)</label>
					<input id="w2-12dd" type="text" inputmode="decimal" bind:value={box12DD} class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm font-mono" />
				</div>
				<div class="flex flex-col gap-1">
					<label for="w2-12w" class="text-xs font-medium">Box 12W HSA ($)</label>
					<input id="w2-12w" type="text" inputmode="decimal" bind:value={box12W} class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm font-mono" />
				</div>
				<div class="flex flex-col gap-1">
					<label for="w2-12aa" class="text-xs font-medium">Box 12AA Roth 401(k) ($)</label>
					<input id="w2-12aa" type="text" inputmode="decimal" bind:value={box12AA} class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm font-mono" />
				</div>
				<div class="flex flex-col gap-1">
					<label for="w2-st" class="text-xs font-medium">Box 15 State</label>
					<input id="w2-st" type="text" maxlength={2} bind:value={stateCode} class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm uppercase" />
				</div>
				<div class="flex flex-col gap-1">
					<label for="w2-sttax" class="text-xs font-medium">Box 17 State Tax WH ($)</label>
					<input id="w2-sttax" type="text" inputmode="decimal" bind:value={stateTax} class="rounded border border-slate-400/50 bg-transparent px-2.5 py-1.5 text-sm font-mono" />
				</div>
			</div>

			<div class="flex justify-end gap-3 pt-2">
				<button
					type="button"
					onclick={() => w2Dialog?.close()}
					class="rounded-lg border border-slate-400/40 px-4 py-2 text-xs font-medium"
				>
					Cancel
				</button>
				<button
					type="submit"
					disabled={savingW2}
					class="rounded-lg bg-sky-600 px-4 py-2 text-xs font-semibold text-white hover:bg-sky-500"
				>
					{savingW2 ? 'Reconciling…' : 'Save & Run Gap-Fill / Audit'}
				</button>
			</div>
		</form>
	{/if}
</dialog>
