/**
 * Connects the resume script on GitHub to this Google Sheet and its Drive folder.
 * Setup steps: resume_builder/README.md. Only requests that carry the key from setup() are answered.
 */
const TAB = 'Jobs';
const RESUME = 'Resume';
const FOLDER = 'Resumes';
const PROFILE = 'resume_profile.json';
const NOTE = 'No resume yet: ';

/** Run this once by hand. It prints the key for GitHub in the execution log. */
function setup() {
  const sheet = SpreadsheetApp.getActiveSpreadsheet();
  const props = PropertiesService.getScriptProperties();
  props.setProperty('SHEET_ID', sheet.getId());
  if (!props.getProperty('KEY')) {
    props.setProperty('KEY', (Utilities.getUuid() + Utilities.getUuid()).replace(/-/g, ''));
  }
  columns_(tab_());
  readProfile_();
  resumeFolder_();
  console.log('Everything was found. Your key for GitHub (keep it secret): ' + props.getProperty('KEY'));
}

function doPost(e) {
  let answer;
  try {
    const request = JSON.parse(e.postData.contents);
    const key = PropertiesService.getScriptProperties().getProperty('KEY');
    if (!key || request.key !== key) {
      answer = { error: 'wrong key' };
    } else if (request.action === 'list') {
      answer = list_();
    } else if (request.action === 'save') {
      answer = withLock_(() => save_(request));
    } else if (request.action === 'note') {
      answer = withLock_(() => note_(request));
    } else {
      answer = { error: 'unknown action' };
    }
  } catch (error) {
    answer = { error: String(error.message || error) };
  }
  return ContentService.createTextOutput(JSON.stringify(answer)).setMimeType(ContentService.MimeType.JSON);
}

function withLock_(work) {
  const lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    return work();
  } finally {
    lock.releaseLock();
  }
}

function spreadsheet_() {
  return SpreadsheetApp.openById(PropertiesService.getScriptProperties().getProperty('SHEET_ID'));
}

function tab_() {
  const tab = spreadsheet_().getSheetByName(TAB);
  if (!tab) throw new Error('The sheet has no tab named ' + TAB);
  return tab;
}

/** Column numbers by header, so that moved columns do no harm. */
function columns_(tab) {
  const headers = tab.getRange(1, 1, 1, tab.getLastColumn()).getValues()[0].map(String);
  const find = (test, name) => {
    const index = headers.findIndex(test);
    if (index < 0) throw new Error('The sheet has no column named ' + name);
    return index + 1;
  };
  return {
    title: find((h) => h.startsWith('Job'), 'Job'),
    company: find((h) => h === 'Company', 'Company'),
    status: find((h) => h === 'My status', 'My status'),
    link: find((h) => h === 'Advert link', 'Advert link'),
    resume: find((h) => h === RESUME, RESUME),
  };
}

function parentFolder_() {
  const parents = DriveApp.getFileById(spreadsheet_().getId()).getParents();
  return parents.hasNext() ? parents.next() : DriveApp.getRootFolder();
}

function resumeFolder_() {
  const parent = parentFolder_();
  const found = parent.getFoldersByName(FOLDER);
  return found.hasNext() ? found.next() : parent.createFolder(FOLDER);
}

function readProfile_() {
  const files = parentFolder_().getFilesByName(PROFILE);
  if (!files.hasNext()) throw new Error(PROFILE + ' is not in the folder of this sheet');
  return JSON.parse(files.next().getBlob().getDataAsString('UTF-8'));
}

function list_() {
  const tab = tab_();
  const col = columns_(tab);
  const count = tab.getLastRow() - 1;
  const jobs = [];
  if (count > 0) {
    const values = tab.getRange(2, 1, count, tab.getLastColumn()).getValues();
    values.forEach((row, i) => {
      const resume = String(row[col.resume - 1]);
      if (!row[col.title - 1] || (resume && !resume.startsWith(NOTE))) return;
      jobs.push({
        row: i + 2,
        title: String(row[col.title - 1]),
        company: String(row[col.company - 1]),
        status: String(row[col.status - 1]),
        link: String(row[col.link - 1]),
      });
    });
  }
  return { profile: readProfile_(), jobs: jobs };
}

/** The Resume cell of a job, found again by link and title because rows may have been sorted meanwhile. */
function resumeCell_(request) {
  const tab = tab_();
  const col = columns_(tab);
  const values = tab.getRange(1, 1, tab.getLastRow(), tab.getLastColumn()).getValues();
  const matches = (row) => String(row[col.link - 1]) === request.link && String(row[col.title - 1]) === request.title;
  const index = values[request.row - 1] && matches(values[request.row - 1]) ? request.row - 1 : values.findIndex(matches);
  if (index < 1) throw new Error('job is no longer in the sheet');
  return tab.getRange(index + 1, col.resume);
}

function isFree_(cell) {
  const text = String(cell.getValue());
  return !text || text.startsWith(NOTE);
}

function save_(request) {
  const cell = resumeCell_(request);
  if (!isFree_(cell)) return { saved: false };
  const folder = resumeFolder_();
  const blob = Utilities.newBlob(Utilities.base64Decode(request.pdf), 'application/pdf', request.name);
  const file = folder.createFile(blob);
  const place = parentFolder_().getName() + '/' + folder.getName() + '/' + request.name;
  cell.setRichTextValue(SpreadsheetApp.newRichTextValue().setText(place).setLinkUrl(file.getUrl()).build());
  cell.setNote(request.hint || '');
  return { saved: true };
}

function note_(request) {
  const cell = resumeCell_(request);
  if (!isFree_(cell)) return { saved: false };
  cell.setValue(NOTE + request.text);
  return { saved: true };
}
