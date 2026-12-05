import { Platform } from 'react-native';
import * as SecureStore from 'expo-secure-store';
import type { StorageBackend } from './backends';

export type { StorageBackend } from './backends';
export { memoryBackend } from './backends';

const webStorageBackend: StorageBackend = {
  getItem: async (key) => {
    try {
      return typeof globalThis.localStorage !== 'undefined' ? globalThis.localStorage.getItem(key) : null;
    } catch {
      return null;
    }
  },
  setItem: async (key, value) => {
    try {
      if (typeof globalThis.localStorage !== 'undefined') {
        globalThis.localStorage.setItem(key, value);
      }
    } catch {
      // Ignore storage quota / private-mode failures on web.
    }
  },
  removeItem: async (key) => {
    try {
      if (typeof globalThis.localStorage !== 'undefined') {
        globalThis.localStorage.removeItem(key);
      }
    } catch {
      // Ignore storage failures on web.
    }
  },
};

export const secureStoreBackend: StorageBackend =
  Platform.OS === 'web'
    ? webStorageBackend
    : {
        getItem: (key) => SecureStore.getItemAsync(key),
        setItem: (key, value) => SecureStore.setItemAsync(key, value).then(() => undefined),
        removeItem: (key) => SecureStore.deleteItemAsync(key).then(() => undefined),
      };
