'use client';

import { useCallback, useEffect, useSyncExternalStore } from 'react';
import { deletePhoto, fetchPhoto, uploadPhoto } from '@/lib/api/photo';
import { cropToOneInchPhoto } from '@/lib/utils/photo';

/**
 * The uploaded profile photo as a data URL, shared by every component on the page
 * (formatting controls and previews), so an upload shows in the preview at once.
 */

type PhotoState = { src: string | null; loaded: boolean };

let state: PhotoState = { src: null, loaded: false };
let loading: Promise<void> | null = null;
const listeners = new Set<() => void>();

const SERVER_STATE: PhotoState = { src: null, loaded: false };

function setState(next: PhotoState) {
  state = next;
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function blobToDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error ?? new Error('Could not read photo.'));
    reader.readAsDataURL(blob);
  });
}

function loadPhoto(): Promise<void> {
  if (!loading) {
    loading = fetchPhoto()
      .then(async (blob) =>
        setState({ src: blob ? await blobToDataUrl(blob) : null, loaded: true })
      )
      .catch((error) => {
        console.error('Failed to load photo:', error);
        setState({ src: null, loaded: true });
        loading = null; // allow a later retry
      });
  }
  return loading;
}

export function useResumePhoto() {
  const snapshot = useSyncExternalStore(
    subscribe,
    () => state,
    () => SERVER_STATE
  );

  useEffect(() => {
    void loadPhoto();
  }, []);

  /** Crop the picked file to the 1-inch format, upload it and show it. */
  const upload = useCallback(async (file: File) => {
    const cropped = await cropToOneInchPhoto(file);
    await uploadPhoto(cropped);
    setState({ src: await blobToDataUrl(cropped), loaded: true });
  }, []);

  const remove = useCallback(async () => {
    await deletePhoto();
    setState({ src: null, loaded: true });
  }, []);

  return { photoSrc: snapshot.src, loaded: snapshot.loaded, upload, remove };
}
