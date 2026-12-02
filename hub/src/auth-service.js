import { createApiAuthService } from './auth-api.js';
import { safeLocalStorage } from './mock-auth.js';
import { createMockAuthService } from './mock-auth-service.js';

export function isMockMode() {
  try {
    return new URLSearchParams(globalThis.location?.search ?? '').get('mock') === '1';
  } catch {
    return false;
  }
}

export function createAuthService() {
  if (isMockMode()) {
    const hubOrigin = globalThis.location?.origin ?? 'http://localhost:4321';
    return createMockAuthService(safeLocalStorage(), { hubOrigin });
  }
  return createApiAuthService();
}
