export interface FaqEntry {
  id: string;
  category: "worker" | "assessor" | "notifications" | "appeals" | "reports" | "offline";
  questionEn: string;
  answerEn: string;
  questionTa: string;
  answerTa: string;
}

export const STATIC_FAQ_ENTRIES: FaqEntry[] = [
  {
    id: "faq-report-vs-cert",
    category: "reports",
    questionEn: "Is a SkillBridge report an official trade certificate?",
    answerEn:
      "No. A SkillBridge report supports the official decision made by your assessor and independent awarding reviewer. It is not a certificate or a standalone pass/fail credential.",
    questionTa:
      "SkillBridge அறிக்கை என்பது அதிகாரப்பூர்வ சான்றிதழா? (NEEDS NATIVE REVIEW)",
    answerTa:
      "இல்லை. இந்த அறிக்கை அதிகாரப்பூர்வ முடிவிற்கு உதவும் ஆவணம் மட்டுமே; இது சான்றிதழ் அல்ல. (NEEDS NATIVE REVIEW)",
  },
  {
    id: "faq-appeals-limits",
    category: "appeals",
    questionEn: "What does filing an appeal do, and can it directly alter my score?",
    answerEn:
      "An appeal asks a human reviewer or administrator to review your concern and provide a written explanation. Appeals never automatically alter recorded scores, evidence statuses, or decisions. Any official change requires the formal reassessment or correction workflow.",
    questionTa:
      "மேல்முறையீடு செய்வதன் மூலம் மதிப்பெண் நேரடியாக மாறுமா? (NEEDS NATIVE REVIEW)",
    answerTa:
      "மேல்முறையீடு மனித மதிப்பாய்வாளரின் விளக்கத்தைக் கோரும் முறையாகும். இது தானாக மதிப்பெண் அல்லது முடிவை மாற்றாது. (NEEDS NATIVE REVIEW)",
  },
  {
    id: "faq-content-free",
    category: "notifications",
    questionEn: "Why do emails and SMS alerts not show my score or decision outcome?",
    answerEn:
      "To protect your privacy, all in-app, email, SMS, WhatsApp, and push alerts remain content-free and never include scores, medical/identity documents, or outcomes. Always sign in to view full details.",
    questionTa:
      "மின்னஞ்சல் மற்றும் SMS அறிவிப்புகளில் மதிப்பெண்கள் ஏன் காட்டப்படுவதில்லை? (NEEDS NATIVE REVIEW)",
    answerTa:
      "உங்கள் தனியுரிமையைக் காக்க அறிவிப்புகளில் மதிப்பெண்களோ முடிவு விவரங்களோ சேர்க்கப்படாது. உள்நுழைந்து பார்க்கவும். (NEEDS NATIVE REVIEW)",
  },
  {
    id: "faq-channel-verify",
    category: "notifications",
    questionEn: "Why must I verify my email or phone again before enabling SMS or Email alerts?",
    answerEn:
      "Opting in to external channels requires confirming that specific email address or mobile number with a one-time verification code. Changing your email or mobile clears earlier external opt-ins until you verify the new contact.",
    questionTa:
      "மின்னஞ்சல் அல்லது SMS அறிவிப்புகளுக்கு தனி சரிபார்ப்பு ஏன் தேவை? (NEEDS NATIVE REVIEW)",
    answerTa:
      "வெளி அறிவிப்புகளைத் தொடங்க அந்தத் தொடர்பு முகவரியை ஒருமுறை குறியீடு மூலம் உறுதிப்படுத்த வேண்டும். (NEEDS NATIVE REVIEW)",
  },
  {
    id: "faq-quiet-hours",
    category: "notifications",
    questionEn: "How do quiet hours affect notifications?",
    answerEn:
      "Non-urgent external messages during your configured quiet hours (default 21:00 to 07:00 Asia/Kolkata) are held until quiet hours end. Mandatory in-app account and decision alerts always appear inside SkillBridge immediately.",
    questionTa:
      "அமைதி நேரங்கள் அறிவிப்புகளை எவ்வாறு பாதிக்கின்றன? (NEEDS NATIVE REVIEW)",
    answerTa:
      "அவசரமற்ற வெளி அறிவிப்புகள் அமைதி நேரத்திற்குப் பிறகு அனுப்பப்படும்; செயலிக்குள் அறிவிப்புகள் உடனே தோன்றும். (NEEDS NATIVE REVIEW)",
  },
  {
    id: "faq-offline-limits",
    category: "offline",
    questionEn: "What can assessors do offline versus online?",
    answerEn:
      "With an offline package prepared and unlocked by passphrase/PIN, assessors can review checklists and save encrypted draft scores, observations, and evidence uploads locally. Starting an assessment (live consent and identity check) and final submission require connectivity and server sync.",
    questionTa:
      "இணையம் இல்லாத போது மதிப்பீட்டாளர்கள் என்ன செய்யலாம்? (NEEDS NATIVE REVIEW)",
    answerTa:
      "இணையமின்றி மதிப்பெண்கள் மற்றும் சான்றுகளைச் சேமிக்கலாம்; ஆனால் மதிப்பீட்டைத் தொடங்கவும் சமர்ப்பிக்கவும் இணைய இணைப்பு அவசியம். (NEEDS NATIVE REVIEW)",
  },
  {
    id: "faq-worker-prep",
    category: "worker",
    questionEn: "What should I complete before my practical assessment?",
    answerEn:
      "Complete your worker profile, review active consents (Data & Media), submit past work experience, review and confirm skills, and choose your target qualification. Your dashboard 'What should I do next?' card tracks every step.",
    questionTa:
      "செயல்முறை மதிப்பீட்டிற்கு முன் என்னென்ன முடிக்க வேண்டும்? (NEEDS NATIVE REVIEW)",
    answerTa:
      "சுயவிவரம், ஒப்புதல்கள், பணி அனுபவம், திறன்கள் மற்றும் தகுதித் தேர்வை பூர்த்தி செய்யவும். (NEEDS NATIVE REVIEW)",
  },
];
