<script lang="ts">
	import { formatCompactCents } from '$lib/graphql/client';

	interface TimelinePoint {
		period: string;
		grossCents: number;
		netCents: number;
		baseCents: number;
		bonusCents: number;
		equityCents: number;
		otherEarningsCents: number;
		hasImputed: boolean;
	}

	let { points = [] }: { points: TimelinePoint[] } = $props();

	const width = 820;
	const height = 270;
	const padLeft = 68;
	const padRight = 20;
	const padTop = 20;
	const padBottom = 42;

	let maxGross = $derived(
		Math.max(100_00, ...points.map((p) => Math.max(p.grossCents, p.baseCents + p.bonusCents + p.equityCents)))
	);

	let innerW = $derived(width - padLeft - padRight);
	let innerH = $derived(height - padTop - padBottom);
	let barW = $derived(points.length > 0 ? Math.max(8, Math.min(44, innerW / points.length - 6)) : 24);

	function yPos(cents: number): number {
		return padTop + innerH - (cents / maxGross) * innerH;
	}

	function xCenter(idx: number): number {
		if (points.length <= 1) return padLeft + innerW / 2;
		return padLeft + ((idx + 0.5) / points.length) * innerW;
	}

	let netPolyline = $derived(
		points.map((p, idx) => `${xCenter(idx)},${yPos(p.netCents)}`).join(' ')
	);
</script>

{#if points.length === 0}
	<div class="rounded-xl border border-dashed border-slate-400/40 p-8 text-center text-sm opacity-75">
		Upload paystubs or a year-end Form W-2 to render your compensation trajectory.
	</div>
{:else}
	<figure class="m-0">
		<svg
			viewBox="0 0 {width} {height}"
			class="w-full h-auto overflow-visible"
			role="img"
			aria-labelledby="comp-chart-title"
		>
			<title id="comp-chart-title">
				Stacked compensation trajectory across {points.length} period(s) showing Base, Bonus, Equity, and Net Pay
			</title>

			{#each [0, 0.25, 0.5, 0.75, 1] as tick}
				{@const val = Math.round(maxGross * tick)}
				{@const y = yPos(val)}
				<line
					x1={padLeft}
					x2={width - padRight}
					y1={y}
					y2={y}
					stroke="currentColor"
					stroke-opacity="0.12"
				/>
				<text
					x={padLeft - 8}
					y={y + 4}
					text-anchor="end"
					font-size="11"
					fill="currentColor"
					opacity="0.65"
				>
					{formatCompactCents(val)}
				</text>
			{/each}

			{#each points as pt, i}
				{@const cx = xCenter(i)}
				{@const bx = cx - barW / 2}
				{@const baseH = (pt.baseCents / maxGross) * innerH}
				{@const bonusH = (pt.bonusCents / maxGross) * innerH}
				{@const eqH = ((pt.equityCents + pt.otherEarningsCents) / maxGross) * innerH}

				<g opacity={pt.hasImputed ? 0.72 : 0.95}>
					<rect
						x={bx}
						y={padTop + innerH - baseH}
						width={barW}
						height={Math.max(0, baseH)}
						fill="#0284c7"
						rx="2"
					/>
					{#if bonusH > 0}
						<rect
							x={bx}
							y={padTop + innerH - baseH - bonusH}
							width={barW}
							height={bonusH}
							fill="#f59e0b"
						/>
					{/if}
					{#if eqH > 0}
						<rect
							x={bx}
							y={padTop + innerH - baseH - bonusH - eqH}
							width={barW}
							height={eqH}
							fill="#8b5cf6"
							rx="2"
						/>
					{/if}
				</g>

				{#if points.length <= 14 || i % Math.ceil(points.length / 10) === 0}
					<text
						x={cx}
						y={height - 12}
						text-anchor="middle"
						font-size="10"
						fill="currentColor"
						opacity="0.7"
					>
						{pt.period}{pt.hasImputed ? '*' : ''}
					</text>
				{/if}
			{/each}

			{#if points.length > 1}
				<polyline
					fill="none"
					stroke="#10b981"
					stroke-width="2.5"
					points={netPolyline}
				/>
			{/if}
			{#each points as pt, i}
				<circle cx={xCenter(i)} cy={yPos(pt.netCents)} r="3.5" fill="#10b981" />
			{/each}
		</svg>

		<figcaption class="mt-3 flex flex-wrap items-center gap-4 text-xs opacity-80">
			<span class="inline-flex items-center gap-1.5">
				<span class="inline-block h-2.5 w-2.5 rounded-xs bg-sky-600" aria-hidden="true"></span>
				Base &amp; Hourly
			</span>
			<span class="inline-flex items-center gap-1.5">
				<span class="inline-block h-2.5 w-2.5 rounded-xs bg-amber-500" aria-hidden="true"></span>
				Bonus &amp; Commission
			</span>
			<span class="inline-flex items-center gap-1.5">
				<span class="inline-block h-2.5 w-2.5 rounded-xs bg-violet-500" aria-hidden="true"></span>
				RSUs &amp; Equity
			</span>
			<span class="inline-flex items-center gap-1.5">
				<span class="inline-block h-2.5 w-2.5 rounded-full bg-emerald-500" aria-hidden="true"></span>
				Net Take-Home
			</span>
			<span class="opacity-70">* Includes W-2 gap-fill imputed periods</span>
		</figcaption>
	</figure>
{/if}
