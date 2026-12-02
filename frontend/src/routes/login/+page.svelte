<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import {
		canUsePasskeys,
		initializeConditionalPasskeyLogin,
		signInWithPasskeyButton
	} from '$lib/auth/passkeys';
	import { onMount } from 'svelte';

	let email = $state('');
	let password = $state('');
	let showPassword = $state(false);
	let totpCode = $state('');
	let needsTotp = $state(false);
	let passkeyAvailable = $state(false);
	let submitting = $state(false);
	let errorMsg = $state('');

	let nextUrl = $derived(page.url.searchParams.get('next') || '/dashboard');

	onMount(async () => {
		passkeyAvailable = await canUsePasskeys();
		await initializeConditionalPasskeyLogin(() => {
			goto(nextUrl);
		});
	});

	async function handleLogin(e: SubmitEvent) {
		e.preventDefault();
		submitting = true;
		errorMsg = '';
		try {
			const res = await fetch('/api/auth/login', {
				method: 'POST',
				credentials: 'include',
				headers: { 'content-type': 'application/json' },
				body: JSON.stringify({
					email,
					password,
					totp_code: needsTotp ? totpCode : null
				})
			});
			if (!res.ok) {
				const body = await res.json().catch(() => ({}));
				if (body.detail === 'MFA_TOTP_REQUIRED') {
					needsTotp = true;
					return;
				}
				errorMsg = body.detail || 'Sign-in failed.';
				return;
			}
			await goto(nextUrl);
		} catch {
			errorMsg = 'Network error while signing in.';
		} finally {
			submitting = false;
		}
	}

	async function handlePasskeyClick() {
		submitting = true;
		errorMsg = '';
		const res = await signInWithPasskeyButton();
		submitting = false;
		if (res.ok) {
			await goto(nextUrl);
		} else if (res.message) {
			errorMsg = res.message;
		}
	}
</script>

<svelte:head>
	<title>Sign In | Paystubr</title>
</svelte:head>

<main class="mx-auto flex min-h-screen max-w-md flex-col justify-center px-6 py-12">
	<div class="rounded-2xl border border-slate-500/25 bg-[var(--card-bg)] p-7 shadow-lg">
		<h1 id="signin-heading" class="text-2xl font-bold">Sign in to Paystubr</h1>
		<p id="signin-instructions" class="mt-1 text-sm opacity-75">
			Enter your email and password or select a saved passkey.
		</p>

		<form onsubmit={handleLogin} class="mt-6 space-y-4" aria-labelledby="signin-heading">
			<div class="flex flex-col gap-1">
				<label for="login-email" class="text-sm font-medium">Email address *</label>
				<!-- svelte-ignore a11y_autofocus -->
				<input
					type="email"
					id="login-email"
					name="email"
					bind:value={email}
					inputmode="email"
					autocomplete="username webauthn"
					autocorrect="off"
					autocapitalize="none"
					spellcheck="false"
					aria-describedby="signin-instructions"
					autofocus
					required
					class="rounded-lg border border-slate-400/50 bg-transparent px-3 py-2.5 text-base"
				/>
			</div>

			<div class="flex flex-col gap-1">
				<div class="flex items-center justify-between">
					<label for="login-password" class="text-sm font-medium">Password *</label>
					<button
						type="button"
						aria-pressed={showPassword}
						onclick={() => (showPassword = !showPassword)}
						class="text-xs font-medium text-sky-600 dark:text-sky-400 hover:underline"
					>
						{showPassword ? 'Hide password' : 'Show password'}
					</button>
				</div>
				<input
					type={showPassword ? 'text' : 'password'}
					id="login-password"
					name="password"
					bind:value={password}
					autocomplete="current-password"
					required
					class="rounded-lg border border-slate-400/50 bg-transparent px-3 py-2.5 text-base"
				/>
			</div>

			{#if needsTotp}
				<div class="flex flex-col gap-1">
					<label for="login-totp" class="text-sm font-medium">Authenticator 2FA Code *</label>
					<input
						type="text"
						id="login-totp"
						name="totp"
						bind:value={totpCode}
						inputmode="numeric"
						autocomplete="one-time-code"
						autocorrect="off"
						spellcheck="false"
						required
						class="rounded-lg border border-slate-400/50 bg-transparent px-3 py-2.5 text-base font-mono"
					/>
				</div>
			{/if}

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
				{submitting ? 'Signing in…' : 'Sign in'}
			</button>
		</form>

		{#if passkeyAvailable}
			<div class="mt-4 border-t border-slate-500/20 pt-4">
				<button
					type="button"
					onclick={handlePasskeyClick}
					disabled={submitting}
					class="w-full rounded-lg border border-slate-400/50 px-4 py-2.5 text-sm font-semibold hover:bg-slate-500/10"
				>
					Sign in with a Passkey
				</button>
			</div>
		{/if}

		<p class="mt-6 text-center text-sm opacity-80">
			Need an account?
			<a href="/register" class="font-medium text-sky-600 dark:text-sky-400 hover:underline">
				Create an account
			</a>
		</p>
	</div>
</main>
