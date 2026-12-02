<script lang="ts">
	import { gqlRequest } from '$lib/graphql/client';

	let {
		jobId = $bindable<string | null>(null),
		promptHint = 'Enter the verification code sent by your payroll provider'
	}: {
		jobId: string | null;
		promptHint?: string;
	} = $props();

	let dialogEl: HTMLDialogElement | undefined = $state();
	let otpCode = $state('');
	let submitting = $state(false);
	let errorMsg = $state('');

	$effect(() => {
		if (!dialogEl) return;
		if (jobId && !dialogEl.open) {
			otpCode = '';
			errorMsg = '';
			dialogEl.showModal();
		} else if (!jobId && dialogEl.open) {
			dialogEl.close();
		}
	});

	async function handleSubmit(e: SubmitEvent) {
		e.preventDefault();
		if (!jobId || !otpCode.trim()) return;
		submitting = true;
		errorMsg = '';
		try {
			await gqlRequest(
				`mutation SubmitSyncMfa($jobId: String!, $code: String!) {
					submitSyncMfa(jobId: $jobId, code: $code)
				}`,
				{ jobId, code: otpCode.trim() }
			);
			jobId = null;
		} catch (err) {
			errorMsg = err instanceof Error ? err.message : 'Failed to submit verification code.';
		} finally {
			submitting = false;
		}
	}

	function handleClose() {
		if (dialogEl) dialogEl.returnValue = '';
		jobId = null;
	}
</script>

<dialog bind:this={dialogEl} aria-labelledby="mfa-dialog-title" onclose={handleClose}>
	<h1 id="mfa-dialog-title" class="text-lg font-semibold">Payroll Sync Verification Required</h1>
	<p id="mfa-dialog-desc" class="mt-1 text-sm opacity-80">{promptHint}</p>

	<form onsubmit={handleSubmit} class="mt-4 space-y-4">
		<div class="flex flex-col gap-1">
			<label for="sync-mfa-code" class="text-sm font-medium">One-Time Verification Code *</label>
			<!-- svelte-ignore a11y_autofocus -->
			<input
				type="text"
				id="sync-mfa-code"
				name="code"
				bind:value={otpCode}
				inputmode="numeric"
				autocomplete="one-time-code"
				autocorrect="off"
				autocapitalize="none"
				spellcheck="false"
				enterkeyhint="done"
				aria-describedby="mfa-dialog-desc"
				required
				autofocus
				class="rounded-lg border border-slate-400/50 bg-transparent px-3 py-2.5 text-base font-mono"
			/>
		</div>

		{#if errorMsg}
			<p role="alert" class="text-sm text-red-500">{errorMsg}</p>
		{/if}

		<div class="flex justify-end gap-3">
			<button
				type="button"
				onclick={() => dialogEl?.close()}
				class="rounded-lg border border-slate-400/40 px-4 py-2 text-sm font-medium"
			>
				Cancel
			</button>
			<button
				type="submit"
				disabled={submitting}
				class="rounded-lg bg-sky-600 px-4 py-2 text-sm font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
			>
				{submitting ? 'Sending…' : 'Verify & Continue Sync'}
			</button>
		</div>
	</form>
</dialog>
