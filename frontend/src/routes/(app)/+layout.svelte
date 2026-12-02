<script lang="ts">
	import { goto, invalidateAll } from '$app/navigation';
	import { page } from '$app/state';
	import MfaModal from '$lib/components/MfaModal.svelte';
	import { connectLiveEvents } from '$lib/graphql/client';
	import { householdStore, type AccessiblePersonItem } from '$lib/stores/household.svelte';
	import { onMount, type Snippet } from 'svelte';

	let {
		data,
		children
	}: {
		data: { user: NonNullable<App.Locals['user']>; accessiblePersons: AccessiblePersonItem[] };
		children: Snippet;
	} = $props();

	let activeMfaJobId = $state<string | null>(null);
	let activeMfaHint = $state('Enter the verification code sent by your payroll provider');

	$effect(() => {
		householdStore.setPersons(data.accessiblePersons);
	});

	onMount(() => {
		const disconnect = connectLiveEvents((ev) => {
			if (ev.event === 'SYNC_AWAITING_MFA') {
				activeMfaJobId = String(ev.payload.jobId || '');
				activeMfaHint = String(
					ev.payload.promptHint || 'Enter the verification code sent by your payroll provider'
				);
			} else if (ev.event === 'DOCUMENT_PROCESSED' || ev.event === 'SYNC_STATUS_CHANGED') {
				householdStore.liveToast = `${ev.event.replaceAll('_', ' ')}: ${ev.payload.status || 'updated'}`;
				invalidateAll();
				setTimeout(() => {
					householdStore.liveToast = null;
				}, 4500);
			}
		});
		return disconnect;
	});

	async function handleLogout() {
		await fetch('/api/auth/logout', { method: 'POST', credentials: 'include' });
		await goto('/login');
	}

	const navLinks = [
		{ href: '/dashboard', label: 'Analytics' },
		{ href: '/paystubs', label: 'Paystubs & Review' },
		{ href: '/w2-taxes', label: 'W-2s & 1040 Taxes' },
		{ href: '/connections', label: 'Payroll Sync' },
		{ href: '/profile-sharing', label: 'Profiles & Sharing' }
	];
</script>

<div class="min-h-screen flex flex-col">
	<header class="border-b border-slate-500/20 bg-[var(--card-bg)] px-4 py-3 sm:px-6">
		<div class="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4">
			<div class="flex items-center gap-6">
				<a href="/dashboard" class="text-lg font-bold tracking-tight text-sky-600 dark:text-sky-400">
					Paystubr
				</a>
				<nav aria-label="Main navigation">
					<ul class="flex flex-wrap items-center gap-1 sm:gap-2">
						{#each navLinks as item}
							{@const active = page.url.pathname.startsWith(item.href)}
							<li>
								<a
									href={item.href}
									aria-current={active ? 'page' : undefined}
									class="rounded-lg px-3 py-1.5 text-sm font-medium {active
										? 'bg-sky-600/15 text-sky-600 dark:text-sky-300'
										: 'opacity-80 hover:bg-slate-500/10'}"
								>
									{item.label}
								</a>
							</li>
						{/each}
					</ul>
				</nav>
			</div>

			<div class="flex flex-wrap items-center gap-3">
				{#if householdStore.persons.length > 1}
					<div
						class="flex items-center gap-1.5 rounded-xl border border-slate-500/25 px-2.5 py-1 text-xs"
						role="group"
						aria-label="Included people in analytics"
					>
						<span class="font-semibold opacity-70">Viewing:</span>
						{#each householdStore.persons as ap}
							{@const selected = householdStore.selectedIds.includes(ap.person.id)}
							<button
								type="button"
								aria-pressed={selected}
								onclick={() => householdStore.togglePerson(ap.person.id)}
								class="rounded-md px-2 py-0.5 font-medium {selected
									? 'bg-sky-600 text-white'
									: 'opacity-65 hover:bg-slate-500/15'}"
							>
								{ap.person.displayName}
								{#if ap.accessRole !== 'OWNER'}
									<span class="opacity-80">({ap.accessRole.toLowerCase().replace('_read', '')})</span>
								{/if}
							</button>
						{/each}
					</div>
				{/if}

				<span class="hidden text-xs opacity-70 md:inline">{data.user.email}</span>
				<button
					type="button"
					onclick={handleLogout}
					class="rounded-lg border border-slate-400/40 px-3 py-1.5 text-xs font-medium hover:bg-slate-500/10"
				>
					Sign out
				</button>
			</div>
		</div>
	</header>

	{#if householdStore.liveToast}
		<div
			role="status"
			aria-live="polite"
			class="mx-auto mt-3 max-w-7xl rounded-lg bg-sky-600 px-4 py-2 text-xs font-medium text-white shadow"
		>
			{householdStore.liveToast}
		</div>
	{/if}

	<main class="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6">
		{@render children()}
	</main>

	<MfaModal bind:jobId={activeMfaJobId} promptHint={activeMfaHint} />
</div>
