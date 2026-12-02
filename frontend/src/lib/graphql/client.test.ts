import { describe, expect, it } from 'vitest';
import { formatCents, formatCompactCents } from './client';

describe('Currency formatting utilities', () => {
	it('formats integer cents accurately to USD', () => {
		expect(formatCents(0)).toBe('$0.00');
		expect(formatCents(625050)).toBe('$6,250.50');
		expect(formatCents(-320000)).toBe('-$3,200.00');
	});

	it('formats large cent values compactly', () => {
		expect(formatCompactCents(18500000)).toBe('$185K');
	});
});
