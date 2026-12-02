<svelte:head>
	<title>Paystubr — Personal &amp; Household Compensation Intelligence</title>
</svelte:head>

<div class="min-h-screen flex flex-col">
	<header class="border-b border-slate-500/20 px-6 py-4">
		<nav class="mx-auto flex max-w-6xl items-center justify-between" aria-label="Primary">
			<span class="text-xl font-bold tracking-tight text-sky-600 dark:text-sky-400">Paystubr</span>
			<div class="flex items-center gap-3">
				<a
					href="/login"
					class="rounded-lg border border-slate-400/40 px-4 py-2 text-sm font-medium hover:bg-slate-500/10"
				>
					Sign in
				</a>
				<a
					href="/register"
					class="rounded-lg bg-sky-600 px-4 py-2 text-sm font-semibold text-white hover:bg-sky-500"
				>
					Create account
				</a>
			</div>
		</nav>
	</header>

	<main class="mx-auto flex max-w-5xl flex-1 flex-col justify-center px-6 py-16">
		<h1 class="text-4xl font-extrabold tracking-tight sm:text-5xl">
			Every paystub, W-2, tax dollar, and benefit—across every job and city.
		</h1>
		<p class="mt-5 max-w-3xl text-lg opacity-80">
			Upload digital or scanned PDFs, connect ADP, Rippling, and Sequoia, impute historical years
			from IRS W-2s, and analyze single or linked-household compensation adjusted for BLS CPI-U
			inflation and BEA Metro Cost of Living.
		</p>

		<div class="mt-8 flex flex-wrap gap-4">
			<a
				href="/register"
				class="rounded-xl bg-sky-600 px-6 py-3 text-base font-semibold text-white hover:bg-sky-500"
			>
				Get Started
			</a>
			<a
				href="/login"
				class="rounded-xl border border-slate-400/50 px-6 py-3 text-base font-semibold hover:bg-slate-500/10"
			>
				Sign In with Passkey or Password
			</a>
		</div>

		<section aria-labelledby="features-heading" class="mt-16 grid gap-6 sm:grid-cols-3">
			<h2 id="features-heading" class="visually-hidden">Core capabilities</h2>
			<article class="rounded-xl border border-slate-500/20 p-5">
				<h3 class="font-semibold">AES-256-GCM Encrypted Vault &amp; OCR</h3>
				<p class="mt-2 text-sm opacity-80">
					Automatic digital &amp; scanned PDF extraction with math checksums and legal-name
					timeline validation.
				</p>
			</article>
			<article class="rounded-xl border border-slate-500/20 p-5">
				<h3 class="font-semibold">Smart W-2 Gap-Fill &amp; 1040 Tax Rates</h3>
				<p class="mt-2 text-sm opacity-80">
					Reconstructs missing pay history from W-2s, flags missing RSU/bonus stubs, and compares
					withheld vs. settled taxes.
				</p>
			</article>
			<article class="rounded-xl border border-slate-500/20 p-5">
				<h3 class="font-semibold">Revocable Household Account Linking</h3>
				<p class="mt-2 text-sm opacity-80">
					Separate logins with directional share/accept permissions and instant revocation by
					either partner.
				</p>
			</article>
		</section>
	</main>

	<footer class="border-t border-slate-500/20 px-6 py-5 text-center text-xs opacity-65">
		Paystubr &mdash; Self-hostable on Synology NAS or Cloud Docker with PostgreSQL Row-Level Security.
	</footer>
</div>
