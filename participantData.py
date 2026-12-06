"""Associated, immutable official-preparation records; legacy CSV APIs stay intact."""
from dataclasses import dataclass, field
import re

import pandas as pd

from certificateDistribution import capitalize_initials_only


@dataclass(frozen=True)
class RowProblem:
    source_row: int | None
    code: str
    related_row: int | None = None


class ParticipantError(ValueError):
    def __init__(self, problems):
        self.problems = tuple(problems)
        details = '; '.join((f'CSV row {p.source_row}: ' if p.source_row is not None else '') +
            p.code + (f' (duplicates row {p.related_row})' if p.related_row is not None else '')
            for p in self.problems)
        super().__init__(details)


# Matches migration 6: ASCII mailbox, btrim spaces and lowercase identity. Do not
# remove dots, plus tags, apostrophes or change domain spelling/IDNA.
_EMAIL = re.compile(r"[A-Za-z0-9][A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]*@[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?[.][A-Za-z]{2,63}")


@dataclass(frozen=True)
class Participant:
    full_name: str = field(repr=False)
    original_email: str = field(repr=False)
    source_row: int | None = None
    email: str = field(init=False, repr=False)
    email_identity: str = field(init=False, repr=False)

    def __post_init__(self):
        def reject(code):
            raise ParticipantError([RowProblem(self.source_row, code)])
        if self.source_row is not None and (type(self.source_row) is not int or self.source_row < 2):
            reject('invalid_source_row')
        if (not isinstance(self.full_name, str) or not self.full_name.strip() or
                re.search(r'[\x00-\x1f\x7f\ud800-\udfff]', self.full_name) or
                len(self.full_name.encode('utf-16-le')) // 2 > 1024):
            reject('invalid_name')
        if not isinstance(self.original_email, str):
            reject('invalid_email')
        email = self.original_email.strip(' ')
        if not _EMAIL.fullmatch(email) or len(email) > 254:
            reject('invalid_email')
        local, domain = email.split('@')
        if (len(local) > 64 or '..' in local or local.endswith('.') or
                re.search(r'(^|[.])-|-([.]|$)|[.][.]', domain)):
            reject('invalid_email')
        name = capitalize_initials_only(self.full_name)
        if len(name.encode('utf-16-le')) // 2 > 1024:
            reject('invalid_name')
        object.__setattr__(self, 'full_name', name)
        object.__setattr__(self, 'email', email)
        object.__setattr__(self, 'email_identity', email.lower())


def single_participant(full_name, email):
    """Same identity/name checks as CSV records, without a CSV source row."""
    return Participant(full_name, email)


@dataclass(frozen=True)
class ParticipantDataset:
    records: tuple[Participant, ...] = field(repr=False)
    problems: tuple[RowProblem, ...]
    ineligible_rows: tuple[int, ...]
    total_rows: int

    def require_valid(self):
        """All-or-nothing official input; invalid eligible rows are never skipped."""
        if self.problems:
            raise ParticipantError(self.problems)
        if not self.records:
            raise ParticipantError([RowProblem(None, 'no_eligible_participants')])
        return self.records


def validate_participants(records):
    records = tuple(records)
    problems, seen = [], {}
    for p in records:
        if not isinstance(p, Participant):
            raise ParticipantError([RowProblem(None, 'invalid_participant_record')])
        if p.email_identity in seen:
            problems.append(RowProblem(p.source_row, 'duplicate_identity', seen[p.email_identity]))
        else:
            seen[p.email_identity] = p.source_row
    if problems or not records:
        raise ParticipantError(problems or [RowProblem(None, 'no_eligible_participants')])
    return records


def read_official_participants(filename, checked_in_only=True):
    """Use existing pandas CSV defaults (including BOM support and missing values).

    Eligibility intentionally matches the legacy nonempty-checkin rule. Row numbers
    are parsed record index + 2, as in existing readers, not physical multiline lines.
    """
    try:
        df = pd.read_csv(filename)
    except (OSError, ValueError, pd.errors.ParserError):
        raise ParticipantError([RowProblem(None, 'csv_unreadable')]) from None
    columns = {'First Name', 'Last Name', 'Email'}
    if checked_in_only:
        columns.add('Checkin Date (UTC)')
    if not columns <= set(df.columns):
        raise ParticipantError([RowProblem(None, 'missing_csv_columns')])
    records, problems, excluded, seen = [], [], [], {}
    for index, row in df.iterrows():
        source = index + 2
        if checked_in_only and (pd.isna(row['Checkin Date (UTC)']) or not str(row['Checkin Date (UTC)']).strip()):
            excluded.append(source)
            continue
        def cell(key):
            return str(row[key]) if pd.notna(row[key]) else ''
        first, last = cell('First Name'), cell('Last Name')
        if not first.strip() or not last.strip():
            problems.append(RowProblem(source, 'missing_first_or_last_name'))
            continue
        try:
            p = Participant(f'{first} {last}', cell('Email'), source)
            if p.email_identity in seen:
                problems.append(RowProblem(source, 'duplicate_identity', seen[p.email_identity]))
            else:
                seen[p.email_identity] = source
                records.append(p)
        except ParticipantError as error:
            problems.extend(error.problems)
    return ParticipantDataset(tuple(records), tuple(problems), tuple(excluded), len(df))
