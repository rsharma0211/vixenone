export interface PrivacySection {
  heading: string;
  paragraphs?: string[];
  items?: string[];
}

export const PRIVACY_CONTENT: {
  title: string;
  lastUpdated: string;
  sections: PrivacySection[];
} = {
  title: 'Privacy notice',
  lastUpdated: 'Last updated: 1 December 2026',
  sections: [
    {
      heading: 'Who we are',
      paragraphs: [
        'VixenOne is a product of WebITmore. If you have a question about this notice or your data, email hello@webitmore.com.',
      ],
    },
    {
      heading: 'What we collect when you request a free trial',
      items: [
        'Your full name, company name, business email, and phone or WhatsApp number.',
        'Your designation, your country, and the area you want to evaluate.',
        'The time you gave consent.',
        'The IP address of the device that sent the request.',
      ],
    },
    {
      heading: 'What we collect when you use VixenOne',
      items: [
        'Your sign-in email and name.',
        'The documents you upload and the evaluations you create.',
      ],
    },
    {
      heading: 'Why we use it',
      items: [
        'To contact you about your trial request.',
        'To set up your trial and give you onboarding and support.',
        'To check that trial requests come from real users, and to find repeated or automated requests.',
        'To run the VixenOne service.',
      ],
    },
    {
      heading: 'How we use your IP address',
      paragraphs: [
        'We use your IP address internally only. We use it to verify users and to find repeated requests. We do not use it for advertising.',
      ],
    },
    {
      heading: 'How long we keep it',
      items: [
        'We keep your IP address while your account is open. We delete it when your account is closed.',
        'If your trial request does not become an account, we delete the request and the IP address after 90 days.',
        'We keep your other trial request details while we follow up with you or while your account is open.',
        'You can ask us to delete your data at any time.',
      ],
    },
    {
      heading: 'Who processes your data',
      items: [
        'Google Cloud and Firebase host the service and manage sign-in.',
        "Google's Gemini service reads the documents you upload to produce your evaluations.",
        'Our email provider sends and receives our emails.',
        'We do not sell your data.',
      ],
    },
    {
      heading: 'Your choices',
      paragraphs: [
        'You can ask us to show, correct, or delete your data. Email hello@webitmore.com.',
      ],
    },
    {
      heading: 'Security',
      paragraphs: [
        'All traffic to VixenOne uses HTTPS. Only WebITmore staff who need your data can access it.',
      ],
    },
    {
      heading: 'Changes to this notice',
      paragraphs: [
        'When we change this notice, we update the date at the top.',
      ],
    },
  ],
};
