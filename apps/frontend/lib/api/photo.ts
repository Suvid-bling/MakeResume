/**
 * Profile photo API (one photo for the app, shown on resumes when showPhoto is on).
 */

import { apiDelete, apiFetch, parseErrorDetail } from './client';

/** The stored photo, or null when none was uploaded. */
export async function fetchPhoto(): Promise<Blob | null> {
  const res = await apiFetch('/photo', { cache: 'no-store' });
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`Failed to load photo (status ${res.status}).`);
  return res.blob();
}

/** Store a JPEG or PNG photo (at most 2 MB), replacing the old one. */
export async function uploadPhoto(photo: Blob): Promise<void> {
  const body = new FormData();
  body.append('file', photo, 'photo.jpg');
  const res = await apiFetch('/photo', { method: 'PUT', body });
  if (!res.ok) {
    const detail = parseErrorDetail(await res.text());
    throw new Error(detail ?? `Failed to upload photo (status ${res.status}).`);
  }
}

export async function deletePhoto(): Promise<void> {
  const res = await apiDelete('/photo');
  if (!res.ok) throw new Error(`Failed to delete photo (status ${res.status}).`);
}
