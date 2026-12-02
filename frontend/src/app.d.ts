declare global {
	namespace App {
		interface Locals {
			user: {
				id: string;
				email: string;
				isAdmin: boolean;
				totpEnabled: boolean;
				registrationMode: string;
				profile: {
					id: string;
					displayName: string;
				};
			} | null;
		}
	}
}

export {};
