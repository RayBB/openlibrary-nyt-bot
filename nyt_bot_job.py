"""Shared Open Library plumbing for the NYT bot scripts."""

import os

from olclient import OpenLibrary, common, config
from olclient.bots import AbstractBotJob

# The client refuses to load records with identifier types it doesn't know, such as
# 'musicbrainz'. We never edit identifiers, so just pass them through untouched.
common.Entity._validate_identifiers = staticmethod(lambda identifiers: None)


class ReadOnlyOpenLibrary(OpenLibrary):
    """A client that never logs in, so dry runs work without credentials."""

    def login(self, credentials):
        pass


class NytBotJob(AbstractBotJob):
    OL_IMPORT_URL_TEMPLATE = 'https://openlibrary.org/isbn/{}'
    REQUEST_TIMEOUT = 60

    def __init__(self, job_name):
        super().__init__(ol=ReadOnlyOpenLibrary(), job_name=job_name)
        self.limit = None  # process every book
        if self.write_changes:
            self.ol = self._login()

    @staticmethod
    def _login() -> OpenLibrary:
        access = os.environ.get('OL_ACCESS_KEY')
        secret = os.environ.get('OL_SECRET_KEY')
        # Without env vars, fall back to the client's own config file (ol.ini)
        credentials = config.Credentials(access, secret) if access and secret else None
        try:
            ol = OpenLibrary(credentials=credentials)
        except ValueError as e:
            raise RuntimeError(
                'Open Library login failed. Check OL_ACCESS_KEY and OL_SECRET_KEY; '
                'get new keys at https://archive.org/account/s3.php'
            ) from e
        if not ol.session.cookies:
            raise RuntimeError('--write-changes needs OL_ACCESS_KEY and OL_SECRET_KEY')
        return ol

    def get_work(self, edition):
        """Returns the edition's work, following redirects left by merged works.
        Saving a redirect would turn it back into a (duplicate) work."""
        if not edition.work_olid:
            raise ValueError(f'No work found for the edition {edition.olid}')
        work = self.ol.Work.get(edition.work_olid)
        for _ in range(5):
            work_type = work.type['key']
            if work_type == '/type/work':
                return work
            if work_type != '/type/redirect':
                break
            work = self.ol.Work.get(work.location.split('/')[-1])
        raise ValueError(f'{edition.work_olid} is not a usable work ({work_type})')

    def save_work(self, work, comment) -> None:
        # The client returns failed responses rather than raising
        self.save(lambda: work.save(comment=comment).raise_for_status())

    def request_book_import(self, isbn) -> None:
        """Requests https://openlibrary.org/isbn/{isbn}, which makes Open Library
        try to import the book. A 404 means it has no source for it (yet)."""
        if not self.write_changes:
            return
        url = self.OL_IMPORT_URL_TEMPLATE.format(isbn)
        response = self.ol.session.get(url, timeout=self.REQUEST_TIMEOUT)
        if response.status_code == 404:
            self.logger.info(f'Open Library could not import {isbn}')
            return
        response.raise_for_status()
