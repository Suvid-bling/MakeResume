'use client';

import React, { useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { useResumePhoto } from '@/hooks/use-resume-photo';
import { useTranslations } from '@/lib/i18n';
import { MAX_SOURCE_PHOTO_BYTES, PHOTO_HEIGHT_MM, PHOTO_WIDTH_MM } from '@/lib/utils/photo';

const ACCEPTED_TYPES = ['image/jpeg', 'image/png', 'image/webp'];

/**
 * Upload, replace or remove the 1-inch (25 x 35 mm) resume photo.
 * The picked image is centre-cropped to the 1-inch ratio before upload.
 */
export function PhotoUpload() {
  const { t } = useTranslations();
  const { photoSrc, upload, remove } = useResumePhoto();
  const inputRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleFile = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    if (!ACCEPTED_TYPES.includes(file.type)) {
      setError(t('builder.formatting.photo.invalidType'));
      return;
    }
    if (file.size > MAX_SOURCE_PHOTO_BYTES) {
      setError(t('builder.formatting.photo.tooLarge'));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await upload(file);
    } catch (err) {
      console.error('Photo upload failed:', err);
      setError(t('builder.formatting.photo.uploadFailed'));
    } finally {
      setBusy(false);
    }
  };

  const handleRemove = async () => {
    setBusy(true);
    setError(null);
    try {
      await remove();
    } catch (err) {
      console.error('Photo delete failed:', err);
      setError(t('builder.formatting.photo.deleteFailed'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex items-start gap-3">
      <div
        className="shrink-0 border border-ink bg-white flex items-center justify-center overflow-hidden"
        style={{ width: `${PHOTO_WIDTH_MM * 2}px`, height: `${PHOTO_HEIGHT_MM * 2}px` }}
      >
        {photoSrc ? (
          // A plain <img>: the source is a data URL.
          // oxlint-disable-next-line next/no-img-element
          <img
            src={photoSrc}
            alt={t('builder.formatting.photo.previewAlt')}
            className="w-full h-full object-cover"
          />
        ) : (
          <span className="font-mono text-xs text-steel text-center px-1">
            {t('builder.formatting.photo.none')}
          </span>
        )}
      </div>
      <div className="flex flex-col gap-2 min-w-0">
        <input
          ref={inputRef}
          type="file"
          accept={ACCEPTED_TYPES.join(',')}
          className="hidden"
          onChange={handleFile}
        />
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => inputRef.current?.click()}
          >
            {photoSrc
              ? t('builder.formatting.photo.replace')
              : t('builder.formatting.photo.upload')}
          </Button>
          {photoSrc && (
            <Button
              type="button"
              size="sm"
              variant="outline-destructive"
              disabled={busy}
              onClick={handleRemove}
            >
              {t('builder.formatting.photo.remove')}
            </Button>
          )}
        </div>
        <p className="font-mono text-xs text-steel">{t('builder.formatting.photo.hint')}</p>
        {error && (
          <p role="alert" className="font-mono text-xs text-destructive">
            {error}
          </p>
        )}
      </div>
    </div>
  );
}
