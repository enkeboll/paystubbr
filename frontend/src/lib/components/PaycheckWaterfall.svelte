<script lang="ts">
	import { formatCents } from '$lib/graphql/client';

	interface SankeyLink {
		source: string;
		target: string;
		valueCents: number;
	}

	let { links = [], grossCents = 0 }: { links: SankeyLink[]; grossCents: number } = $props();

	let outflows = $derived(links.filter((l) => l.source === 'Gross Pay' && l.target !== 'Total Compensation'));
	let inflows = $derived(links.filter((l) => l.target === 'Gross Pay'));

	const palette: Record<string, string> = {
		'Net Take-Home Pay': '#10b981',
		'Taxes Withheld': '#ef4444',
		'Pre-Tax 401(k) & HSA': '#0284c7',
		'Roth, Mega Backdoor & ESPP': '#8b5cf6',
		'Healthcare Premiums': '#f59e0b',
		'Other Pre-Tax': '#64748b',
		'Other Post-Tax': '#94a3b8'
	};
</script>

{#if grossCents <= 0}
	<p class="text-sm opacity-75">No gross pay outflows to visualize yet.</p>
{:else}
	<div class="space-y-4">
		<div>
			<div class="mb-1.5 flex items-center justify-between text-xs font-medium opacity-80">
				<span>Earnings Sources &rarr; Gross Pay ({formatCents(grossCents)})</span>
			</div>
			<div class="flex h-5 w-full overflow-hidden rounded-full bg-slate-500/15" role="presentation">
				{#each inflows as item}
					{@const pct = Math.max(1, (item.valueCents / grossCents) * 100)}
					<div
						style="width: {pct}%; background-color: {item.source.includes('Equity')
							? '#8b5cf6'
							: item.source.includes('Bonus')
								? '#f59e0b'
								: '#0284c7'};"
					></div>
				{/each}
			</div>
			<ul class="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-xs">
				{#each inflows as item}
					<li>
						<span class="font-medium">{item.source}:</span>
						{formatCents(item.valueCents)} ({((item.valueCents / grossCents) * 100).toFixed(1)}%)
					</li>
				{/each}
			</ul>
		</div>

		<div>
			<div class="mb-1.5 flex items-center justify-between text-xs font-medium opacity-80">
				<span>Gross Pay Allocation Waterfall</span>
			</div>
			<div class="flex h-7 w-full overflow-hidden rounded-lg bg-slate-500/15" role="presentation">
				{#each outflows as flow}
					{@const pct = Math.max(0.8, (flow.valueCents / grossCents) * 100)}
					<div
						style="width: {pct}%; background-color: {palette[flow.target] || '#64748b'};"
					></div>
				{/each}
			</div>

			<dl class="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
				{#each outflows as flow}
					<div class="flex items-center justify-between rounded-lg border border-slate-500/20 px-3 py-2 text-xs">
						<dt class="flex items-center gap-2 font-medium">
							<span
								class="inline-block h-2.5 w-2.5 rounded-full"
								style="background-color: {palette[flow.target] || '#64748b'};"
								aria-hidden="true"
							></span>
							{flow.target}
						</dt>
						<dd class="font-mono">
							{formatCents(flow.valueCents)}
							<span class="opacity-65">({((flow.valueCents / grossCents) * 100).toFixed(1)}%)</span>
						</dd>
					</div>
				{/each}
			</dl>
		</div>
	</div>
{/if}
