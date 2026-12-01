import React from 'react';
import { SUPPORT_EMAIL } from '@/lib/trialConfig';

interface SupportEmailTextProps {
  text: string;
}

export const SupportEmailText: React.FC<SupportEmailTextProps> = ({ text }) => {
  if (!text.includes(SUPPORT_EMAIL)) {
    return <>{text}</>;
  }

  const parts = text.split(SUPPORT_EMAIL);

  return (
    <>
      {parts.map((part, index) => (
        <React.Fragment key={index}>
          {part}
          {index < parts.length - 1 && (
            <a
              href={`mailto:${SUPPORT_EMAIL}`}
              className="text-navy underline hover:text-navy/80"
            >
              {SUPPORT_EMAIL}
            </a>
          )}
        </React.Fragment>
      ))}
    </>
  );
};
