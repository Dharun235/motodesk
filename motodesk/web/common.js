// Shared by the call page and the admin page: languages, sign-in, and small DOM helpers.
const $ = id => document.getElementById(id);

const STRINGS = {
  en: {
    language: 'Language', password: 'Password', signIn: 'Sign in', signOut: 'Sign out', wrongPassword: 'That password is not right. Check it and try again.',
    offline: 'Could not reach the server. Check your connection and try again.',
    title: 'Call the showroom. Maya answers, in your language.',
    lead: 'Maya is the AI at the front desk of {showroom}, a bike showroom in {city}. She knows the stock and prices, works out loan payments and books test rides.',
    dial: 'Maya’s phone number', browserCall: 'Or call from this browser', call: 'Call Maya', mute: 'Mute microphone', unmute: 'Unmute microphone', hangUp: 'Hang up',
    connecting: 'Connecting. If your browser asks for the microphone, allow it.', connected: 'Connected. Maya speaks first.', ended: 'Call ended.',
    micBlocked: 'Maya cannot hear you without the microphone. Allow it in your browser settings, then call again.',
    noConnect: 'The call did not connect. Check your internet and call again.', busy: 'Calls are not available right now. Try again in a few minutes.',
    noBrowser: 'Browser calls are switched off at the moment.',
    captions: 'What is being said', tryAsking: 'Things to ask her', maya: 'Maya', you: 'You',
    ask1: 'Which scooters do you have under one lakh rupees?', ask2: 'What is the monthly payment on a Bulbul with 20,000 down?', ask3: 'Can we speak Spanish? I want to test ride the Toucan on Saturday.',
    booked: 'Test ride booked', changed: 'Test ride moved', cancelled: 'Test ride cancelled', callback: 'A salesperson will call back', waitlisted: 'On the waiting list', emi: 'Monthly payment', months: 'months',
    adminLink: 'Showroom staff', admin: 'Leads and bookings', adminLead: 'For showroom staff. Sign in to see calls, test rides and callbacks.',
    refresh: 'Refresh', back: 'Call page', calls: 'Calls', rides: 'Coming test rides', callbacks: 'Call back', waitlist: 'Waiting for stock',
    noCalls: 'No calls yet. Each call appears here with a summary a few seconds after it ends.', noRides: 'No test rides coming up.', noCallbacks: 'Nobody is waiting for a call.', noWaitlist: 'Nobody is waiting for a bike.',
    hot: 'Ready to buy', warm: 'Interested', cold: 'Just asking', next: 'Next step', budget: 'Budget', transcript: 'Read the conversation', unnamed: 'Name not given', browserCaller: 'Browser call', any: 'Any colour',
    minutes: '{used} of {limit} talk minutes used today', ring: 'Have Maya call a customer', ringHint: 'Phone number with country code', ringButton: 'Call them', ringing: 'Maya is calling {to}.', ringBad: 'Enter the number with + and the country code, for example +919876543210.', ringFailed: 'Twilio did not place the call: {why}',
  },
  ta: {
    language: 'மொழி', password: 'கடவுச்சொல்', signIn: 'உள்நுழை', signOut: 'வெளியேறு', wrongPassword: 'கடவுச்சொல் சரியில்லை. சரிபார்த்து மீண்டும் முயற்சி செய்யுங்கள்.',
    offline: 'சர்வரை அணுக முடியவில்லை. இணையத்தைச் சரிபார்த்து மீண்டும் முயற்சி செய்யுங்கள்.',
    title: 'ஷோரூமுக்கு அழையுங்கள். மாயா உங்கள் மொழியில் பேசுவார்.',
    lead: '{city} நகரின் {showroom} பைக் ஷோரூமின் AI உதவியாளர் மாயா. ஸ்டாக், விலை சொல்வார், EMI கணக்கிடுவார், டெஸ்ட் ரைடு பதிவு செய்வார்.',
    dial: 'மாயாவின் போன் எண்', browserCall: 'அல்லது இந்த உலாவியிலிருந்து அழையுங்கள்', call: 'மாயாவை அழை', mute: 'மைக்கை நிறுத்து', unmute: 'மைக்கை இயக்கு', hangUp: 'அழைப்பை முடி',
    connecting: 'இணைக்கிறது. மைக் அனுமதி கேட்டால் அனுமதியுங்கள்.', connected: 'இணைந்தது. மாயா முதலில் பேசுவார்.', ended: 'அழைப்பு முடிந்தது.',
    micBlocked: 'மைக் இல்லாமல் மாயாவுக்கு நீங்கள் பேசுவது கேட்காது. உலாவி அமைப்பில் அனுமதித்து மீண்டும் அழையுங்கள்.',
    noConnect: 'அழைப்பு இணையவில்லை. இணையத்தைச் சரிபார்த்து மீண்டும் அழையுங்கள்.', busy: 'இப்போது அழைக்க முடியாது. சில நிமிடங்கள் கழித்து முயற்சி செய்யுங்கள்.',
    noBrowser: 'உலாவி அழைப்பு இப்போது நிறுத்தப்பட்டுள்ளது.',
    captions: 'உரையாடல்', tryAsking: 'இப்படிக் கேட்கலாம்', maya: 'மாயா', you: 'நீங்கள்',
    ask1: 'ஒரு லட்சத்துக்குள் என்ன ஸ்கூட்டர் இருக்கு?', ask2: 'இருபதாயிரம் முன்பணம் கட்டினா புல்புல் ஸ்கூட்டருக்கு EMI எவ்வளவு?', ask3: 'சனிக்கிழமை டூக்கன் டெஸ்ட் ரைடு வேணும்.',
    booked: 'டெஸ்ட் ரைடு பதிவானது', changed: 'டெஸ்ட் ரைடு மாற்றப்பட்டது', cancelled: 'டெஸ்ட் ரைடு ரத்தானது', callback: 'விற்பனையாளர் திரும்ப அழைப்பார்', waitlisted: 'காத்திருப்புப் பட்டியலில் சேர்ந்தது', emi: 'மாத EMI', months: 'மாதங்கள்',
    adminLink: 'ஷோரூம் ஊழியர்கள்', admin: 'வாடிக்கையாளர்களும் பதிவுகளும்', adminLead: 'ஷோரூம் ஊழியர்களுக்கு மட்டும். அழைப்புகள், டெஸ்ட் ரைடுகளைப் பார்க்க உள்நுழையுங்கள்.',
    refresh: 'புதுப்பி', back: 'அழைப்புப் பக்கம்', calls: 'அழைப்புகள்', rides: 'வரும் டெஸ்ட் ரைடுகள்', callbacks: 'திரும்ப அழைக்க', waitlist: 'ஸ்டாக் காத்திருப்பு',
    noCalls: 'இன்னும் அழைப்புகள் இல்லை. அழைப்பு முடிந்த சில நொடிகளில் சுருக்கம் இங்கே வரும்.', noRides: 'வரும் டெஸ்ட் ரைடுகள் இல்லை.', noCallbacks: 'யாரும் அழைப்புக்குக் காத்திருக்கவில்லை.', noWaitlist: 'யாரும் பைக்குக்குக் காத்திருக்கவில்லை.',
    hot: 'வாங்கத் தயார்', warm: 'ஆர்வம் உள்ளது', cold: 'விசாரணை மட்டும்', next: 'அடுத்து செய்ய', budget: 'பட்ஜெட்', transcript: 'உரையாடலைப் படி', unnamed: 'பெயர் சொல்லவில்லை', browserCaller: 'உலாவி அழைப்பு', any: 'எந்த நிறமும்',
    minutes: 'இன்று {limit} நிமிடங்களில் {used} பயன்பட்டது', ring: 'மாயா வாடிக்கையாளரை அழைக்கட்டும்', ringHint: 'நாட்டுக் குறியீட்டுடன் போன் எண்', ringButton: 'அழை', ringing: 'மாயா {to} எண்ணை அழைக்கிறார்.', ringBad: '+ மற்றும் நாட்டுக் குறியீட்டுடன் எண்ணை உள்ளிடுங்கள், எ.கா. +919876543210.', ringFailed: 'Twilio அழைக்கவில்லை: {why}',
  },
  hi: {
    language: 'भाषा', password: 'पासवर्ड', signIn: 'साइन इन करें', signOut: 'साइन आउट', wrongPassword: 'पासवर्ड सही नहीं है। जाँचकर फिर कोशिश करें।',
    offline: 'सर्वर से संपर्क नहीं हो सका। इंटरनेट जाँचकर फिर कोशिश करें।',
    title: 'शोरूम को कॉल करें। माया आपकी भाषा में बात करेगी।',
    lead: 'माया {city} के बाइक शोरूम {showroom} की AI सहायक है। वह स्टॉक और कीमत बताती है, EMI निकालती है और टेस्ट राइड बुक करती है।',
    dial: 'माया का फ़ोन नंबर', browserCall: 'या इसी ब्राउज़र से कॉल करें', call: 'माया को कॉल करें', mute: 'माइक बंद करें', unmute: 'माइक चालू करें', hangUp: 'कॉल काटें',
    connecting: 'कॉल लग रही है। ब्राउज़र माइक की अनुमति माँगे तो दे दें।', connected: 'कॉल जुड़ गई। पहले माया बोलेगी।', ended: 'कॉल खत्म हुई।',
    micBlocked: 'माइक के बिना माया आपको सुन नहीं सकती। ब्राउज़र सेटिंग में अनुमति देकर फिर कॉल करें।',
    noConnect: 'कॉल नहीं जुड़ी। इंटरनेट जाँचकर फिर कॉल करें।', busy: 'अभी कॉल नहीं हो सकती। कुछ मिनट बाद कोशिश करें।',
    noBrowser: 'ब्राउज़र कॉल अभी बंद है।',
    captions: 'बातचीत', tryAsking: 'ऐसे पूछ सकते हैं', maya: 'माया', you: 'आप',
    ask1: 'एक लाख के अंदर कौन से स्कूटर हैं?', ask2: 'बीस हज़ार डाउन पेमेंट पर बुलबुल की EMI कितनी होगी?', ask3: 'शनिवार को टूकन की टेस्ट राइड चाहिए।',
    booked: 'टेस्ट राइड बुक हुई', changed: 'टेस्ट राइड बदली गई', cancelled: 'टेस्ट राइड रद्द हुई', callback: 'सेल्सपर्सन आपको कॉल करेगा', waitlisted: 'वेटिंग लिस्ट में जोड़ा गया', emi: 'मासिक EMI', months: 'महीने',
    adminLink: 'शोरूम स्टाफ़', admin: 'ग्राहक और बुकिंग', adminLead: 'शोरूम स्टाफ़ के लिए। कॉल, टेस्ट राइड और कॉलबैक देखने के लिए साइन इन करें।',
    refresh: 'रीफ़्रेश', back: 'कॉल पेज', calls: 'कॉल', rides: 'आने वाली टेस्ट राइड', callbacks: 'वापस कॉल करें', waitlist: 'स्टॉक का इंतज़ार',
    noCalls: 'अभी कोई कॉल नहीं। कॉल खत्म होने के कुछ सेकंड बाद उसका सार यहाँ दिखेगा।', noRides: 'कोई टेस्ट राइड नहीं है।', noCallbacks: 'किसी को कॉल का इंतज़ार नहीं है।', noWaitlist: 'किसी को बाइक का इंतज़ार नहीं है।',
    hot: 'खरीदने को तैयार', warm: 'रुचि है', cold: 'सिर्फ़ पूछताछ', next: 'अगला कदम', budget: 'बजट', transcript: 'बातचीत पढ़ें', unnamed: 'नाम नहीं बताया', browserCaller: 'ब्राउज़र कॉल', any: 'कोई भी रंग',
    minutes: 'आज {limit} में से {used} मिनट इस्तेमाल हुए', ring: 'माया से ग्राहक को कॉल करवाएँ', ringHint: 'देश कोड के साथ फ़ोन नंबर', ringButton: 'कॉल करें', ringing: 'माया {to} पर कॉल कर रही है।', ringBad: '+ और देश कोड के साथ नंबर लिखें, जैसे +919876543210।', ringFailed: 'Twilio ने कॉल नहीं लगाई: {why}',
  },
};
const LANGUAGES = { en: 'English', ta: 'தமிழ்', hi: 'हिन्दी' };

let lang = localStorage.getItem('lang') || 'en';
let info = {};
let onLanguage = () => {};  // a page redraws its own content here

function t(key, values = {}) {
  return STRINGS[lang][key].replace(/\{(\w+)\}/g, (_, name) => values[name] ?? info[name] ?? '');
}

// Elements say which string they show with data-t. `say` changes that string later, so it survives a language switch.
function draw(node) { node.textContent = node.dataset.t ? t(node.dataset.t, JSON.parse(node.dataset.values || '{}')) : ''; }
function say(node, key = '', values = {}, error = false) {
  node.dataset.t = key;
  node.dataset.values = JSON.stringify(values);
  node.classList.toggle('error', error);
  draw(node);
}

function setLanguage(next) {
  lang = next in STRINGS ? next : 'en';
  localStorage.setItem('lang', lang);
  document.documentElement.lang = lang;
  $('lang').value = lang;
  document.querySelectorAll('[data-t]').forEach(draw);
  onLanguage();
}

function el(tag, className = '', text = '', ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  node.append(...children);
  return node;
}

function post(path, body = {}) {
  return fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
}

// Returns true once signed in; otherwise explains why on `status`.
async function signIn(role, password, status) {
  try {
    const reply = await post(`/login/${role}`, { password });
    if (!reply.ok) say(status, reply.status === 401 ? 'wrongPassword' : 'busy', {}, true);
    return reply.ok;
  } catch { say(status, 'offline', {}, true); return false; }
}

async function start() {
  for (const [code, name] of Object.entries(LANGUAGES)) $('lang').append(new Option(name, code));
  $('lang').addEventListener('change', () => setLanguage($('lang').value));
  info = await (await fetch('/info')).json();
  document.querySelectorAll('.showroom').forEach(node => { node.textContent = info.showroom; });
  setLanguage(lang);
}
