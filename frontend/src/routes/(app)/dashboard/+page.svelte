<script lang="ts">
	import CompChart from '$lib/components/CompChart.svelte';
	import PaycheckWaterfall from '$lib/components/PaycheckWaterfall.svelte';
	import { formatCents, gqlRequest } from '$lib/graphql/client';
	import { householdStore } from '$lib/stores/household.svelte';
	import { onMount } from 'svelte';

	interface MetroOption {
		msaCode: string;
		msaName: string;
		rppAllItems: number;
	}

	let adjustmentMode = $state<'NOMINAL' | 'INFLATION_ONLY' | 'INFLATION_AND_COL'>('NOMINAL');
	let targetColMsaCode = $state('US_AVG');
	let granularity = $state<'MONTHLY' | 'ANNUAL'>('MONTHLY');
	let includeImputed = $state(true);

	let metros = $state<MetroOption[]>([]);
	let latestCpiMonth = $state('2026-12');
	let loading = $state(true);
	let errorMsg = $state('');

	interface AnalyticsData {
		adjustmentMode: string;
		targetCpiMonth: string;
		targetColMsaCode: string;
		paystubCount: number;
		imputedPaystubCount: number;
		totalCompensationCents: number;
		grossPayCents: number;
		netPayCents: number;
		totalTaxesWithheldCents: number;
		totalTaxesSettledCents: number;
		healthcareEmployeeCents: number;
		healthcareEmployerCents: number;
		retirementAndSavingsCents: number;
		employerMatchAndHsaCents: number;
		savingsRatePct: number;
		timeline: Array<{
			period: string;
			grossCents: number;
			netCents: number;
			baseCents: number;
			bonusCents: number;
			equityCents: number;
			otherEarningsCents: number;
			hasImputed: boolean;
		}>;
		annualTaxes: Array<{
			taxYear: number;
			grossCents: number;
			fedWithheldCents: number;
			stateWithheldCents: number;
			localWithheldCents: number;
			ficaCents: number;
			sdiPfmlCents: number;
			totalWithheldCents: number;
			settlementAdjustmentCents: number;
			totalSettledTaxCents: number;
			withheldEffectiveRatePct: number;
			settledEffectiveRatePct: number;
			hasSettlement: boolean;
		}>;
		sankeyLinks: Array<{ source: string; target: string; valueCents: number }>;
	}

	let report = $state<AnalyticsData | null>(null);

	onMount(async () => {
		try {
			const ref = await gqlRequest<{
				economicReference: { latestCpiMonth: string; metros: MetroOption[] };
			}>(`query EconRef {
				economicReference {
					latestCpiMonth
					metros { msaCode msaName rppAllItems }
				}
			}`);
			metros = ref.economicReference.metros;
			latestCpiMonth = ref.economicReference.latestCpiMonth;
		} catch {
			// Seed fallback
		}
	});

	async function loadAnalytics() {
		if (householdStore.selectedIds.length === 0) return;
		loading = true;
		errorMsg = '';
		try {
			const res = await gqlRequest<{ compensationAnalytics: AnalyticsData }>(
				`query CompAnalytics(
					$personIds: [String!],
					$adjustmentMode: String!,
					$targetColMsaCode: String,
					$includeImputed: Boolean!,
					$granularity: String!
				) {
					compensationAnalytics(
						personIds: $personIds,
						adjustmentMode: $adjustmentMode,
						targetColMsaCode: $targetColMsaCode,
						includeImputed: $includeImputed,
						granularity: $granularity
					) {
						adjustmentMode
						targetCpiMonth
						targetColMsaCode
						paystubCount
						imputedPaystubCount
						totalCompensationCents
						grossPayCents
						netPayCents
						totalTaxesWithheldCents
						totalTaxesSettledCents
						healthcareEmployeeCents
						healthcareEmployerCents
						retirementAndSavingsCents
						employerMatchAndHsaCents
						savingsRatePct
						timeline {
							period grossCents netCents baseCents bonusCents equityCents otherEarningsCents hasImputed
						}
						annualTaxes {
							taxYear grossCents fedWithheldCents stateWithheldCents localWithheldCents
							ficaCents sdiPfmlCents totalWithheldCents settlementAdjustmentCents
							totalSettledTaxCents withheldEffectiveRatePct settledEffectiveRatePct hasSettlement
						}
						sankeyLinks { source target valueCents }
					}
				}`,
				{
					personIds: householdStore.selectedIds,
					adjustmentMode,
					targetColMsaCode,
					includeImputed,
					granularity
				}
			);
			report = res.compensationAnalytics;
		} catch (err) {
			errorMsg = err instanceof Error ? err.message : 'Could not load analytics.';
		} finally {
			loading = false;
		}
	}

	$effect(() => {
		const _deps = [
			householdStore.selectedIds.join(','),
			adjustmentMode,
			targetColMsaCode,
			includeImputed,
			granularity
		];
		void _deps;
		loadAnalytics();
	});
</script>

<svelte:head>
	<title>Compensation Analytics | Paystubr</title>
</svelte:head>

<div class="space-y-6">
	<div class="flex flex-wrap items-end justify-between gap-4">
		<div>
			<h1 class="text-2xl font-bold">Compensation, Tax &amp; Benefits Analytics</h1>
			<p class="text-sm opacity-75">
				Track nominal, CPI-U inflation-adjusted, or metro Cost-of-Living purchasing power across
				jobs and linked accounts.
			</p>
		</div>
		<a
			href="/paystubs"
			class="rounded-lg bg-sky-600 px-4 py-2 text-sm font-semibold text-white hover:bg-sky-500"
		>
			+ Upload Paystubs or W-2
		</a>
	</div>

	<section
		aria-label="Economic normalization controls"
		class="rounded-xl border border-slate-500/20 bg-[var(--card-bg)] p-4"
	>
		<div class="flex flex-wrap items-center gap-6">
			<fieldset class="flex flex-wrap items-center gap-3">
				<legend class="text-xs font-semibold uppercase tracking-wider opacity-70 mb-1">
					Dollar Basis
				</legend>
				<div class="flex items-center gap-1.5">
					<input
						type="radio"
						id="mode-nominal"
						name="adj_mode"
						value="NOMINAL"
						bind:group={adjustmentMode}
					/>
					<label for="mode-nominal" class="text-sm">Nominal USD</label>
				</div>
				<div class="flex items-center gap-1.5">
					<input
						type="radio"
						id="mode-cpi"
						name="adj_mode"
						value="INFLATION_ONLY"
						bind:group={adjustmentMode}
					/>
					<label for="mode-cpi" class="text-sm">Inflation-Adjusted ({latestCpiMonth} CPI-U)</label>
				</div>
				<div class="flex items-center gap-1.5">
					<input
						type="radio"
						id="mode-col"
						name="adj_mode"
						value="INFLATION_AND_COL"
						bind:group={adjustmentMode}
					/>
					<label for="mode-col" class="text-sm">CPI + City Cost of Living (BEA RPP)</label>
				</div>
			</fieldset>

			{#if adjustmentMode === 'INFLATION_AND_COL' && metros.length > 0}
				<div class="flex flex-col gap-1">
					<label for="target-msa" class="text-xs font-semibold uppercase tracking-wider opacity-70">
						Normalize Purchasing Power To
					</label>
					<select
						id="target-msa"
						name="target_msa"
						bind:value={targetColMsaCode}
						class="rounded-lg border border-slate-400/50 bg-[var(--card-bg)] px-2.5 py-1.5 text-sm"
					>
						{#each metros as m}
							<option value={m.msaCode}>{m.msaName} (RPP {m.rppAllItems})</option>
						{/each}
					</select>
				</div>
			{/if}

			<fieldset class="flex items-center gap-3">
				<legend class="text-xs font-semibold uppercase tracking-wider opacity-70 mb-1">
					Grouping
				</legend>
				<div class="flex items-center gap-1.5">
					<input
						type="radio"
						id="gran-month"
						name="granularity"
						value="MONTHLY"
						bind:group={granularity}
					/>
					<label for="gran-month" class="text-sm">Monthly</label>
				</div>
				<div class="flex items-center gap-1.5">
					<input
						type="radio"
						id="gran-year"
						name="granularity"
						value="ANNUAL"
						bind:group={granularity}
					/>
					<label for="gran-year" class="text-sm">Annual</label>
				</div>
			</fieldset>

			<div class="flex items-center gap-2 pt-3">
				<input
					type="checkbox"
					id="incl-imputed"
					name="include_imputed"
					bind:checked={includeImputed}
				/>
				<label for="incl-imputed" class="text-sm">Include W-2 gap-fill stubs</label>
			</div>
		</div>
	</section>

	{#if errorMsg}
		<p role="alert" class="rounded-lg bg-red-500/10 p-3 text-sm text-red-500">{errorMsg}</p>
	{/if}

	{#if report}
		<section aria-label="Summary metrics" class="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
			<article class="rounded-xl border border-slate-500/20 bg-[var(--card-bg)] p-4">
				<h2 class="text-xs font-semibold uppercase tracking-wider opacity-70">
					Total Realized Comp
				</h2>
				<p class="mt-1 text-2xl font-bold">{formatCents(report.totalCompensationCents)}</p>
				<p class="mt-1 text-xs opacity-70">
					Gross {formatCents(report.grossPayCents)} across {report.paystubCount} periods
				</p>
			</article>

			<article class="rounded-xl border border-slate-500/20 bg-[var(--card-bg)] p-4">
				<h2 class="text-xs font-semibold uppercase tracking-wider opacity-70">Net Take-Home Pay</h2>
				<p class="mt-1 text-2xl font-bold text-emerald-600 dark:text-emerald-400">
					{formatCents(report.netPayCents)}
				</p>
				<p class="mt-1 text-xs opacity-70">
					{report.grossPayCents > 0
						? ((report.netPayCents / report.grossPayCents) * 100).toFixed(1)
						: '0.0'}% of Gross Pay
				</p>
			</article>

			<article class="rounded-xl border border-slate-500/20 bg-[var(--card-bg)] p-4">
				<h2 class="text-xs font-semibold uppercase tracking-wider opacity-70">
					Taxes (Settled vs. Withheld)
				</h2>
				<p class="mt-1 text-2xl font-bold text-red-600 dark:text-red-400">
					{formatCents(report.totalTaxesSettledCents)}
				</p>
				<p class="mt-1 text-xs opacity-70">
					Withheld: {formatCents(report.totalTaxesWithheldCents)} ({report.grossPayCents > 0
						? ((report.totalTaxesSettledCents / report.grossPayCents) * 100).toFixed(1)
						: '0.0'}% settled rate)
				</p>
			</article>

			<article class="rounded-xl border border-slate-500/20 bg-[var(--card-bg)] p-4">
				<h2 class="text-xs font-semibold uppercase tracking-wider opacity-70">
					Healthcare &amp; Retirement
				</h2>
				<p class="mt-1 text-2xl font-bold text-sky-600 dark:text-sky-400">
					{report.savingsRatePct}% Savings
				</p>
				<p class="mt-1 text-xs opacity-70">
					Health premiums: {formatCents(report.healthcareEmployeeCents)} (Employer: {formatCents(
						report.healthcareEmployerCents
					)})
				</p>
			</article>
		</section>

		<section class="rounded-xl border border-slate-500/20 bg-[var(--card-bg)] p-5">
			<div class="mb-4 flex items-center justify-between">
				<h2 class="text-base font-semibold">Compensation Trajectory</h2>
				{#if loading}
					<span class="text-xs opacity-60">Refreshing…</span>
				{/if}
			</div>
			<CompChart points={report.timeline} />
		</section>

		<section class="rounded-xl border border-slate-500/20 bg-[var(--card-bg)] p-5">
			<h2 class="mb-4 text-base font-semibold">Paycheck Flow Breakdown</h2>
			<PaycheckWaterfall links={report.sankeyLinks} grossCents={report.grossPayCents} />
		</section>

		<section aria-labelledby="annual-tax-caption">
			<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
			<div tabindex="0" role="region" aria-labelledby="annual-tax-caption" class="table-wrapper">
				<table>
					<caption id="annual-tax-caption" class="px-4 py-3 text-start text-base font-semibold">
						Annual Tax Burden (Withheld vs. Settled Form 1040)
					</caption>
					<thead>
						<tr>
							<th>Tax Year</th>
							<th>Gross Pay</th>
							<th>Federal WH</th>
							<th>FICA (SS + Med)</th>
							<th>State / Local / SDI</th>
							<th>Withheld Rate</th>
							<th>1040 Settlement</th>
							<th>Settled Effective Rate</th>
						</tr>
					</thead>
					<tbody>
						{#if report.annualTaxes.length === 0}
							<tr>
								<td colspan="8" class="text-center opacity-70">No annual tax records yet.</td>
							</tr>
						{:else}
							{#each report.annualTaxes as row}
								<tr>
									<th scope="row">{row.taxYear}</th>
									<td data-label="Gross Pay">{formatCents(row.grossCents)}</td>
									<td data-label="Federal WH">{formatCents(row.fedWithheldCents)}</td>
									<td data-label="FICA">{formatCents(row.ficaCents)}</td>
									<td data-label="State/Local/SDI">
										{formatCents(row.stateWithheldCents + row.localWithheldCents + row.sdiPfmlCents)}
									</td>
									<td data-label="Withheld Rate">{row.withheldEffectiveRatePct}%</td>
									<td data-label="1040 Settlement">
										{#if row.hasSettlement}
											<span
												class={row.settlementAdjustmentCents < 0
													? 'text-emerald-600 dark:text-emerald-400'
													: 'text-amber-600 dark:text-amber-400'}
											>
												{row.settlementAdjustmentCents < 0 ? 'Refund ' : 'Owed '}
												{formatCents(Math.abs(row.settlementAdjustmentCents))}
											</span>
										{:else}
											<a href="/w2-taxes" class="text-xs text-sky-600 dark:text-sky-400 hover:underline">
												+ Add 1040 refund/owed
											</a>
										{/if}
									</td>
									<td data-label="Settled Rate" class="font-semibold">
										{row.settledEffectiveRatePct}%
									</td>
								</tr>
							{/each}
						{/if}
					</tbody>
				</table>
			</div>
		</section>
	{/if}
</div>
