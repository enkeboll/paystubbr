<script lang="ts">
	import { invalidateAll } from '$app/navigation';
	import { formatCents, gqlRequest } from '$lib/graphql/client';
	import { householdStore } from '$lib/stores/household.svelte';

	interface LineItemRow {
		id?: string;
		category: string;
		canonicalType: string;
		rawLabel: string;
		currentCents: number;
		ytdCents: number | null;
	}

	interface PaystubRow {
		id: string;
		personId: string;
		employmentId: string;
		employerName: string;
		documentId: string | null;
		source: string;
		payDate: string;
		periodStart: string | null;
		periodEnd: string | null;
		grossCents: number;
		netCents: number;
		totalTaxesCents: number;
		preTaxDeductionsCents: number;
		postTaxDeductionsCents: number;
		extractedEmployeeName: string | null;
		isImputed: boolean;
		reviewStatus: string;
		validationNotes: Array<{ code: string; severity: string; message: string }>;
		lineItems: LineItemRow[];
	}

	let stubs = $state<PaystubRow[]>([]);
	let searchQuery = $state('');
	let targetUploadPersonId = $state('');
	let uploading = $state(false);
	let uploadSummary = $state('');

	// Review Modal state
	let reviewDialog: HTMLDialogElement | undefined = $state();
	let activeStub = $state<PaystubRow | null>(null);
	let editPayDate = $state('');
	let editGrossDollars = $state('0.00');
	let editNetDollars = $state('0.00');
	let editItems = $state<LineItemRow[]>([]);
	let addExtractedAsLegalName = $state(false);
	let legalNameKind = $state('MARRIED');
	let savingReview = $state(false);

	$effect(() => {
		if (!targetUploadPersonId && householdStore.primaryWritablePersonId) {
			targetUploadPersonId = householdStore.primaryWritablePersonId;
		}
	});

	async function fetchStubs() {
		if (householdStore.selectedIds.length === 0) return;
		const res = await gqlRequest<{ paystubs: PaystubRow[] }>(
			`query ListPaystubs($personIds: [String!]) {
				paystubs(personIds: $personIds, includeImputed: true) {
					id personId employmentId employerName documentId source payDate periodStart periodEnd
					grossCents netCents totalTaxesCents preTaxDeductionsCents postTaxDeductionsCents
					extractedEmployeeName isImputed reviewStatus validationNotes
					lineItems { id category canonicalType rawLabel currentCents ytdCents }
				}
			}`,
			{ personIds: householdStore.selectedIds }
		);
		stubs = res.paystubs;
	}

	$effect(() => {
		const _ids = householdStore.selectedIds.join(',');
		void _ids;
		fetchStubs();
	});

	let needsReviewStubs = $derived(stubs.filter((s) => s.reviewStatus === 'NEEDS_REVIEW'));
	let filteredStubs = $derived(
		stubs.filter((s) => {
			if (!searchQuery.trim()) return true;
			const q = searchQuery.toLowerCase();
			return (
				s.employerName.toLowerCase().includes(q) ||
				s.payDate.includes(q) ||
				s.source.toLowerCase().includes(q)
			);
		})
	);

	async function handleFileUpload(e: SubmitEvent) {
		e.preventDefault();
		const form = e.currentTarget as HTMLFormElement;
		const fileInput = form.querySelector<HTMLInputElement>('#pdf-files');
		if (!fileInput?.files || fileInput.files.length === 0) return;

		uploading = true;
		uploadSummary = '';
		const fd = new FormData();
		fd.append('person_id', targetUploadPersonId);
		fd.append('process_sync', 'true');
		for (const f of Array.from(fileInput.files)) {
			fd.append('files', f);
		}

		try {
			const res = await fetch('/api/documents/upload', {
				method: 'POST',
				credentials: 'include',
				body: fd
			});
			const json = await res.json();
			const items = json.results || [];
			uploadSummary = items
				.map(
					(r: { filename: string; status: string; error?: string }) =>
						`${r.filename}: ${r.status}${r.error ? ` (${r.error})` : ''}`
				)
				.join(' | ');
			form.reset();
			await invalidateAll();
			await fetchStubs();
		} catch {
			uploadSummary = 'Upload failed due to a network error.';
		} finally {
			uploading = false;
		}
	}

	function openReviewModal(stub: PaystubRow) {
		activeStub = stub;
		editPayDate = stub.payDate;
		editGrossDollars = (stub.grossCents / 100).toFixed(2);
		editNetDollars = (stub.netCents / 100).toFixed(2);
		editItems = stub.lineItems.map((i) => ({ ...i }));
		addExtractedAsLegalName = stub.validationNotes.some((n) => n.code === 'IDENTITY_MISMATCH');
		reviewDialog?.showModal();
	}

	async function submitReviewApproval(e: SubmitEvent) {
		e.preventDefault();
		if (!activeStub) return;
		savingReview = true;
		try {
			await gqlRequest(
				`mutation ApproveStub(
					$paystubId: String!,
					$payDate: Date,
					$grossCents: Int,
					$netCents: Int,
					$lineItems: [LineItemInput!],
					$addName: Boolean!,
					$nameKind: String!
				) {
					approvePaystubReview(
						paystubId: $paystubId,
						payDate: $payDate,
						grossCents: $grossCents,
						netCents: $netCents,
						lineItems: $lineItems,
						addExtractedNameAsLegal: $addName,
						legalNameKind: $nameKind
					) { id reviewStatus }
				}`,
				{
					paystubId: activeStub.id,
					payDate: editPayDate,
					grossCents: Math.round(parseFloat(editGrossDollars || '0') * 100),
					netCents: Math.round(parseFloat(editNetDollars || '0') * 100),
					lineItems: editItems.map((i) => ({
						category: i.category,
						canonicalType: i.canonicalType,
						rawLabel: i.rawLabel,
						currentCents: i.currentCents,
						ytdCents: i.ytdCents
					})),
					addName: addExtractedAsLegalName,
					nameKind: legalNameKind
				}
			);
			reviewDialog?.close();
			activeStub = null;
			await invalidateAll();
			await fetchStubs();
		} finally {
			savingReview = false;
		}
	}
</script>

<svelte:head>
	<title>Paystubs &amp; Document Vault | Paystubr</title>
</svelte:head>

<div class="space-y-6">
	<h1 class="text-2xl font-bold">Paystubs &amp; Encrypted Document Vault</h1>

	<section
		aria-labelledby="upload-heading"
		class="rounded-xl border border-slate-500/20 bg-[var(--card-bg)] p-5"
	>
		<h2 id="upload-heading" class="text-base font-semibold">
			Upload Digital or Scanned PDFs (Paystubs &amp; W-2s)
		</h2>
		<p class="mt-1 text-xs opacity-75">
			Files are encrypted at rest with per-account AES-256-GCM keys, OCR'd automatically if scanned,
			and validated against math checksums and your legal name history.
		</p>

		<form onsubmit={handleFileUpload} class="mt-4 flex flex-wrap items-end gap-4">
			{#if householdStore.persons.filter((p) => p.accessRole === 'OWNER' || p.accessRole === 'COLLABORATOR').length > 1}
				<div class="flex flex-col gap-1">
					<label for="upload-person" class="text-xs font-medium">Target Person</label>
					<select
						id="upload-person"
						name="person_id"
						bind:value={targetUploadPersonId}
						class="rounded-lg border border-slate-400/50 bg-[var(--card-bg)] px-3 py-2 text-sm"
					>
						{#each householdStore.persons.filter((p) => p.accessRole === 'OWNER' || p.accessRole === 'COLLABORATOR') as ap}
							<option value={ap.person.id}>{ap.person.displayName}</option>
						{/each}
					</select>
				</div>
			{/if}

			<div class="flex flex-1 flex-col gap-1">
				<label for="pdf-files" class="text-xs font-medium">Select one or more PDF files *</label>
				<input
					type="file"
					id="pdf-files"
					name="files"
					accept="application/pdf,.pdf"
					multiple
					required
					class="rounded-lg border border-slate-400/50 px-3 py-2 text-sm"
				/>
			</div>

			<button
				type="submit"
				disabled={uploading}
				class="rounded-lg bg-sky-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
			>
				{uploading ? 'Encrypting & Extracting…' : 'Upload & Extract'}
			</button>
		</form>

		{#if uploadSummary}
			<p role="status" aria-live="polite" class="mt-3 text-xs font-medium text-sky-600 dark:text-sky-400">
				{uploadSummary}
			</p>
		{/if}
	</section>

	{#if needsReviewStubs.length > 0}
		<section
			aria-labelledby="quarantine-heading"
			class="rounded-xl border border-amber-500/40 bg-amber-500/10 p-5"
		>
			<h2 id="quarantine-heading" class="text-base font-semibold text-amber-700 dark:text-amber-300">
				Needs Review ({needsReviewStubs.length}) &mdash; Excluded from Analytics Until Confirmed
			</h2>
			<ul class="mt-3 space-y-2">
				{#each needsReviewStubs as item}
					<li class="flex flex-wrap items-center justify-between gap-3 rounded-lg bg-[var(--card-bg)] p-3 text-sm">
						<div>
							<span class="font-semibold">{item.employerName}</span> &bull; {item.payDate} &bull;
							Gross {formatCents(item.grossCents)}
							<ul class="mt-1 text-xs text-amber-600 dark:text-amber-400">
								{#each item.validationNotes as note}
									<li>{note.message}</li>
								{/each}
							</ul>
						</div>
						<button
							type="button"
							onclick={() => openReviewModal(item)}
							class="rounded-lg bg-amber-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-amber-500"
						>
							Inspect &amp; Approve
						</button>
					</li>
				{/each}
			</ul>
		</section>
	{/if}

	<section aria-labelledby="stubs-table-caption" class="space-y-3">
		<search>
			<form onsubmit={(e) => e.preventDefault()} class="flex items-center gap-3">
				<label for="stub-filter" class="text-sm font-medium">Filter paystubs:</label>
				<input
					type="search"
					id="stub-filter"
					name="q"
					bind:value={searchQuery}
					autocorrect="off"
					spellcheck="false"
					class="rounded-lg border border-slate-400/50 bg-[var(--card-bg)] px-3 py-1.5 text-sm"
				/>
			</form>
		</search>

		<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
		<div tabindex="0" role="region" aria-labelledby="stubs-table-caption" class="table-wrapper">
			<table>
				<caption id="stubs-table-caption" class="visually-hidden">All recorded paystubs</caption>
				<thead>
					<tr>
						<th>Pay Date</th>
						<th>Employer</th>
						<th>Source</th>
						<th>Gross Pay</th>
						<th>Taxes</th>
						<th>Pre/Post Deductions</th>
						<th>Net Pay</th>
						<th>Status</th>
						<th>Actions</th>
					</tr>
				</thead>
				<tbody>
					{#if filteredStubs.length === 0}
						<tr>
							<td colspan="9" class="text-center opacity-70">No paystubs match your selection.</td>
						</tr>
					{:else}
						{#each filteredStubs as s}
							<tr>
								<th scope="row">{s.payDate}</th>
								<td data-label="Employer">{s.employerName}</td>
								<td data-label="Source">
									<span class="rounded bg-slate-500/15 px-2 py-0.5 text-xs font-mono">
										{s.source}
									</span>
								</td>
								<td data-label="Gross Pay">{formatCents(s.grossCents)}</td>
								<td data-label="Taxes">{formatCents(s.totalTaxesCents)}</td>
								<td data-label="Deductions">
									{formatCents(s.preTaxDeductionsCents + s.postTaxDeductionsCents)}
								</td>
								<td data-label="Net Pay" class="font-semibold">{formatCents(s.netCents)}</td>
								<td data-label="Status">
									<span
										class="rounded px-2 py-0.5 text-xs font-semibold {s.reviewStatus === 'VALID'
											? 'bg-emerald-500/15 text-emerald-600 dark:text-emerald-400'
											: 'bg-amber-500/20 text-amber-600 dark:text-amber-300'}"
									>
										{s.reviewStatus}
									</span>
								</td>
								<td data-label="Actions">
									<button
										type="button"
										onclick={() => openReviewModal(s)}
										class="text-xs font-medium text-sky-600 dark:text-sky-400 hover:underline"
									>
										View / Edit
									</button>
								</td>
							</tr>
						{/each}
					{/if}
				</tbody>
			</table>
		</div>
	</section>
</div>

<dialog
	bind:this={reviewDialog}
	aria-labelledby="review-modal-title"
	onclose={() => {
		if (reviewDialog) reviewDialog.returnValue = '';
		activeStub = null;
	}}
>
	{#if activeStub}
		<div class="flex items-center justify-between border-b border-slate-500/20 pb-3">
			<h1 id="review-modal-title" class="text-lg font-bold">
				Review Paystub &mdash; {activeStub.employerName} ({activeStub.payDate})
			</h1>
			<button
				type="button"
				onclick={() => reviewDialog?.close()}
				class="rounded-lg border border-slate-400/40 px-2.5 py-1 text-xs"
			>
				Close
			</button>
		</div>

		<div class="mt-4 grid gap-4 lg:grid-cols-2">
			{#if activeStub.documentId}
				<div class="h-[26rem] overflow-hidden rounded-lg border border-slate-500/25">
					<iframe
						title="Encrypted Source Paystub PDF"
						src="/api/documents/{activeStub.documentId}/pdf"
						class="h-full w-full"
					></iframe>
				</div>
			{/if}

			<form onsubmit={submitReviewApproval} class="space-y-4">
				<div class="grid grid-cols-3 gap-3">
					<div class="flex flex-col gap-1">
						<label for="rev-date" class="text-xs font-medium">Pay Date *</label>
						<input
							type="date"
							id="rev-date"
							name="pay_date"
							bind:value={editPayDate}
							required
							class="rounded border border-slate-400/50 bg-transparent px-2 py-1.5 text-sm"
						/>
					</div>
					<div class="flex flex-col gap-1">
						<label for="rev-gross" class="text-xs font-medium">Gross ($)</label>
						<input
							type="text"
							id="rev-gross"
							name="gross"
							inputmode="decimal"
							bind:value={editGrossDollars}
							class="rounded border border-slate-400/50 bg-transparent px-2 py-1.5 text-sm font-mono"
						/>
					</div>
					<div class="flex flex-col gap-1">
						<label for="rev-net" class="text-xs font-medium">Net ($)</label>
						<input
							type="text"
							id="rev-net"
							name="net"
							inputmode="decimal"
							bind:value={editNetDollars}
							class="rounded border border-slate-400/50 bg-transparent px-2 py-1.5 text-sm font-mono"
						/>
					</div>
				</div>

				{#if activeStub.extractedEmployeeName}
					<div class="rounded-lg border border-slate-500/20 p-3 text-xs">
						<div>
							Extracted Employee Name: <strong>{activeStub.extractedEmployeeName}</strong>
						</div>
						<div class="mt-2 flex flex-wrap items-center gap-3">
							<div class="flex items-center gap-1.5">
								<input
									type="checkbox"
									id="add-legal-name"
									name="add_legal"
									bind:checked={addExtractedAsLegalName}
								/>
								<label for="add-legal-name">Save to my Legal Name history as:</label>
							</div>
							<select
								aria-label="Legal name classification"
								bind:value={legalNameKind}
								class="rounded border border-slate-400/50 bg-[var(--card-bg)] px-2 py-1 text-xs"
							>
								<option value="MARRIED">Married Name</option>
								<option value="BIRTH">Birth / Maiden Name</option>
								<option value="COURT_ORDERED">Court-Ordered Name</option>
								<option value="ALIAS">Preferred Alias</option>
							</select>
						</div>
					</div>
				{/if}

				<div class="max-h-56 overflow-y-auto space-y-2 border-t border-slate-500/20 pt-2">
					<div class="text-xs font-semibold opacity-75">
						Line Items (Edits automatically teach Paystubr this employer's labels)
					</div>
					{#each editItems as item, idx}
						<div class="grid grid-cols-12 items-center gap-2 text-xs">
							<span class="col-span-4 truncate font-medium">{item.rawLabel}</span>
							<select
								aria-label="Category for {item.rawLabel}"
								bind:value={editItems[idx].category}
								class="col-span-4 rounded border border-slate-400/40 bg-[var(--card-bg)] px-1.5 py-1"
							>
								<option value="EARNING">EARNING</option>
								<option value="TAX">TAX</option>
								<option value="PRE_TAX_DEDUCTION">PRE_TAX</option>
								<option value="POST_TAX_DEDUCTION">POST_TAX</option>
								<option value="EMPLOYER_CONTRIBUTION">EMPLOYER</option>
							</select>
							<input
								type="text"
								aria-label="Canonical type for {item.rawLabel}"
								bind:value={editItems[idx].canonicalType}
								class="col-span-4 rounded border border-slate-400/40 bg-transparent px-1.5 py-1 font-mono"
							/>
						</div>
					{/each}
				</div>

				<div class="flex justify-end gap-3 pt-2">
					<button
						type="button"
						onclick={() => reviewDialog?.close()}
						class="rounded-lg border border-slate-400/40 px-4 py-2 text-xs font-medium"
					>
						Cancel
					</button>
					<button
						type="submit"
						disabled={savingReview}
						class="rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-500"
					>
						{savingReview ? 'Saving…' : 'Approve & Learn Labels'}
					</button>
				</div>
			</form>
		</div>
	{/if}
</dialog>
