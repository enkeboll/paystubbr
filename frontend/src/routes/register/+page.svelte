<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';

	let fullName = $state('');
	let email = $state('');
	let password = $state('');
	let inviteCode = $state(page.url.searchParams.get('invite') || '');
	let showPassword = $state(false);
	let submitting = $state(false);
	let errorMsg = $state('');

	async function handleRegister(e: SubmitEvent) {
		e.preventDefault();
		submitting = true;
		errorMsg = '';
		try {
			const res = await fetch('/api/auth/register', {
				method: 'POST',
				credentials: 'include',
				headers: { 'content-type': 'application/json' },
				body: JSON.stringify({
					email,
					password,
					full_legal_name: fullName,
					invite_code: inviteCode || null
				})
			});
			if (!res.ok) {
				const body = await res.json().catch(() => ({}));
				errorMsg = body.detail || 'Registration failed.';
				return;
			}
			await goto('/dashboard');
		} catch {
			errorMsg = 'Network error creating account.';
		} finally {
			submitting = false;
		}
	}
</script>

<svelte:head>
	<title>Create Account | Paystubr</title>
</svelte:head>

<main class="mx-auto flex min-h-screen max-w-md flex-col justify-center px-6 py-12">
	<div class="rounded-2xl border border-slate-500/25 bg-[var(--card-bg)] p-7 shadow-lg">
		<h1 id="register-heading" class="text-2xl font-bold">Create your Paystubr account</h1>
		<p class="mt-1 text-sm opacity-75">
			Each person has their own encrypted vault and can link with household partners after signing up.
		</p>

		<form onsubmit={handleRegister} class="mt-6 space-y-4" aria-labelledby="register-heading">
			<div class="flex flex-col gap-1">
				<label for="reg-name" class="text-sm font-medium">Current Full Legal Name *</label>
				<input
					type="text"
					id="reg-name"
					name="full_name"
					bind:value={fullName}
					autocomplete="name"
					aria-describedby="name-hint"
					required
					class="rounded-lg border border-slate-400/50 bg-transparent px-3 py-2.5 text-base"
				/>
				<span id="name-hint" class="text-xs opacity-70">
					Used to validate paystubs &amp; W-2s. You can add prior/maiden legal names anytime.
				</span>
			</div>

			<div class="flex flex-col gap-1">
				<label for="reg-email" class="text-sm font-medium">Email address *</label>
				<input
					type="email"
					id="reg-email"
					name="email"
					bind:value={email}
					inputmode="email"
					autocomplete="email"
					autocorrect="off"
					autocapitalize="none"
					spellcheck="false"
					required
					class="rounded-lg border border-slate-400/50 bg-transparent px-3 py-2.5 text-base"
				/>
			</div>

			<div class="flex flex-col gap-1">
				<div class="flex items-center justify-between">
					<label for="reg-password" class="text-sm font-medium">Password *</label>
					<button
						type="button"
						aria-pressed={showPassword}
						onclick={() => (showPassword = !showPassword)}
						class="text-xs font-medium text-sky-600 dark:text-sky-400 hover:underline"
					>
						{showPassword ? 'Hide' : 'Show'}
					</button>
				</div>
				<input
					type={showPassword ? 'text' : 'password'}
					id="reg-password"
					name="password"
					bind:value={password}
					autocomplete="new-password"
					minlength={8}
					aria-describedby="pw-hint"
					required
					class="rounded-lg border border-slate-400/50 bg-transparent px-3 py-2.5 text-base"
				/>
				<span id="pw-hint" class="text-xs opacity-70">8 or more characters.</span>
			</div>

			<div class="flex flex-col gap-1">
				<label for="reg-invite" class="text-sm font-medium">Invite Code (if invite-only)</label>
				<input
					type="text"
					id="reg-invite"
					name="invite_code"
					bind:value={inviteCode}
					autocorrect="off"
					autocapitalize="none"
					spellcheck="false"
					class="rounded-lg border border-slate-400/50 bg-transparent px-3 py-2.5 text-sm font-mono"
				/>
			</div>

			{#if errorMsg}
				<p role="alert" class="rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-500">
					{errorMsg}
				</p>
			{/if}

			<button
				type="submit"
				disabled={submitting}
				class="w-full rounded-lg bg-sky-600 px-4 py-2.5 text-base font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
			>
				{submitting ? 'Creating encrypted vault…' : 'Create account'}
			</button>
		</form>

		<p class="mt-6 text-center text-sm opacity-80">
			Already have an account?
			<a href="/login" class="font-medium text-sky-600 dark:text-sky-400 hover:underline">Sign in</a>
		</p>
	</div>
</main>
