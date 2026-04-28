// Butler Adventure Ladder — Firebase configuration
// --------------------------------------------------
// This file holds the Firebase keys for the project. It lives next to
// index.html in the GitHub repo.
//
// Is it safe for these keys to be in a public repo? Yes. Firebase web keys
// are designed to be public — they identify the project but don't grant
// access. The access control lives entirely in the Firestore security
// rules in Firebase Console (Firestore → Rules), which check the
// signed-in user's verified email against an allow-list defined there.
// No PII lives in this file.
// --------------------------------------------------

export const firebaseConfig = {
  apiKey: "AIzaSyC4mzamLsAusi0ri4wwxbBKVeP33rmizK0",
  authDomain: "butler-adventure-ladder.firebaseapp.com",
  projectId: "butler-adventure-ladder",
  storageBucket: "butler-adventure-ladder.firebasestorage.app",
  messagingSenderId: "610554866492",
  appId: "1:610554866492:web:b340c74aafb3e7939d4c39",
  measurementId: "G-91BH1BC0Q1"
};
