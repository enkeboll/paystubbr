export interface AccessiblePersonItem {
	accessRole: string;
	shareId: string | null;
	person: {
		id: string;
		userId: string;
		displayName: string;
		defaultColMsaCode: string | null;
		legalNames: Array<{
			id: string;
			fullName: string;
			kind: string;
			effectiveFrom: string | null;
			effectiveTo: string | null;
			graceDays: number;
		}>;
		residencePeriods: Array<{
			id: string;
			city: string;
			stateCode: string;
			postalCode: string | null;
			msaCode: string;
			msaName: string;
			effectiveFrom: string;
			effectiveTo: string | null;
		}>;
		employments: Array<{
			id: string;
			personId: string;
			employerName: string;
			employerEin: string | null;
			jobTitle: string | null;
			payFrequency: string;
			workCity: string | null;
			workState: string | null;
			startDate: string;
			endDate: string | null;
		}>;
	};
}

class HouseholdSelection {
	persons = $state<AccessiblePersonItem[]>([]);
	selectedIds = $state<string[]>([]);
	liveToast = $state<string | null>(null);

	setPersons(items: AccessiblePersonItem[]) {
		this.persons = items;
		const validIds = new Set(items.map((p) => p.person.id));
		const kept = this.selectedIds.filter((id) => validIds.has(id));
		this.selectedIds = kept.length > 0 ? kept : items.map((p) => p.person.id);
	}

	togglePerson(id: string) {
		if (this.selectedIds.includes(id)) {
			if (this.selectedIds.length > 1) {
				this.selectedIds = this.selectedIds.filter((x) => x !== id);
			}
		} else {
			this.selectedIds = [...this.selectedIds, id];
		}
	}

	selectAll() {
		this.selectedIds = this.persons.map((p) => p.person.id);
	}

	get primaryWritablePersonId(): string {
		const own = this.persons.find((p) => p.accessRole === 'OWNER');
		return own ? own.person.id : (this.persons[0]?.person.id ?? '');
	}
}

export const householdStore = new HouseholdSelection();
