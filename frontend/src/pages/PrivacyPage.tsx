import React from 'react';
import { Link } from 'react-router-dom';
import { ArrowLeft } from 'lucide-react';
import { PRIVACY_CONTENT } from '@/lib/privacyContent';
import { SupportEmailText } from '@/components/SupportEmailText';

export const PrivacyPage: React.FC = () => {
  return (
    <div className="min-h-screen bg-background text-text flex flex-col">
      <header className="sticky top-0 z-40 h-16 border-b border-border bg-background/95 backdrop-blur-sm">
        <div className="max-w-4xl mx-auto h-full px-4 sm:px-6 lg:px-8 flex items-center justify-between">
          <Link to="/" className="flex items-center">
            <img src="/logo.png" alt="VixenOne" className="h-10 w-auto" />
          </Link>
          <Link
            to="/"
            className="inline-flex items-center gap-1.5 text-sm font-medium text-navy hover:underline"
          >
            <ArrowLeft className="w-4 h-4" />
            <span>Back to home</span>
          </Link>
        </div>
      </header>

      <main className="flex-1 max-w-4xl w-full mx-auto px-4 sm:px-6 lg:px-8 py-12 sm:py-16">
        <div className="space-y-8">
          <div className="space-y-2 border-b border-border pb-6">
            <h1 className="text-3xl sm:text-4xl font-bold text-text tracking-tight">
              {PRIVACY_CONTENT.title}
            </h1>
            <p className="text-sm text-muted">{PRIVACY_CONTENT.lastUpdated}</p>
          </div>

          <div className="space-y-8">
            {PRIVACY_CONTENT.sections.map((section) => (
              <section key={section.heading} className="space-y-3">
                <h2 className="text-lg font-semibold text-text tracking-tight">
                  {section.heading}
                </h2>
                {section.paragraphs?.map((paragraph) => (
                  <p key={paragraph} className="text-base text-text leading-relaxed">
                    <SupportEmailText text={paragraph} />
                  </p>
                ))}
                {section.items && (
                  <ul className="list-disc pl-6 space-y-2 text-base text-text leading-relaxed">
                    {section.items.map((item) => (
                      <li key={item}>
                        <SupportEmailText text={item} />
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            ))}
          </div>
        </div>
      </main>
    </div>
  );
};
