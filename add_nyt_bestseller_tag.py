"""
A bot to add a NYT bestseller tags 'nyt:{list_name_encoded}={published_date}'
and 'New York Times bestseller' to each book from the list of ISBNs.

The list of bestsellers to add is a json file of the following format:
[
    {
        "list_name_encoded": "business-books",
        "published_date": "2020-07-12",
        "isbns": [
            "9780735211292",
            "9780399592522"
        ]
    },
]
This script would be called from the command line like so:
$ python3 add_nyt_bestseller_tag.py --file=~/nyt_bstslrs.json
Nothing is saved to Open Library unless --write-changes is passed.
NOTE: This script checks if there is a tag on a book that starts with
'nyt:' and if the book has such a tag the script does nothing.
If there is no such book with requested isbn in the OL, the script makes request
by the book isbn https://openlibrary.org/isbn/{isbn} , triggering auto import
"""

import json
from signal import signal, SIGINT
import logging

from tqdm import tqdm
from dotenv import load_dotenv

from nyt_bot_job import NytBotJob

load_dotenv()  # take environment variables from .env

class AddNytBestsellerJob(NytBotJob):
    NYT_TAG_PREFIX = 'nyt:'
    NYT_TAG_BESTSELLER = 'New York Times bestseller'

    def __init__(self):
        super().__init__(job_name='AddNytBestseller')
        # You can change this to logging.DEBUG if you want to see all logs
        self.logger.setLevel(logging.INFO)

    def __need_to_add_nyt_bestseller_tag(self, work) -> bool:
        """Returns False if the book already has
        a tag that starts with 'nyt:'"""
        try:
            subjects_to_add = (self.NYT_TAG_PREFIX, self.NYT_TAG_BESTSELLER)
            return not any(subj.startswith(subjects_to_add) for subj in work.subjects)
        except AttributeError:
            self.logger.debug(f'Failed to check subjects for work {work.olid}, no subject list exist')
            return True

    def __add_tags(self, work, new_tags) -> None:
        """Adds a new tag to a work"""
        try:
            work.subjects.extend(new_tags)
        except AttributeError:
            work.subjects = new_tags

    def __save_job_results(self, job_results) -> None:
        self.logger.info(f'Job execution results: {repr(job_results)}')
        with open('results/add_nyt_bestseller_result.json', 'w', encoding='utf-8') as f:
            json.dump(job_results, f, ensure_ascii=False, indent=4)

    def __process_found_bestseller_edition(self, bstslr_record_isbn,
        bstslr_edition, new_tags, comment, job_results) -> None:
        work = self.get_work(bstslr_edition)
        if self.__need_to_add_nyt_bestseller_tag(work):
            self.logger.info(
                f'The NYT tags to be added for the work {work.olid} of the edition {bstslr_record_isbn}')
            self.__add_tags(work, new_tags)
            self.save_work(work, comment)
            job_results['tags_added'] += 1
        else:
            self.logger.debug(f'A NYT tag already exists for the work {work.olid} of the edition {bstslr_record_isbn}')
            job_results['tags_already_exist'] += 1

    def __process_bestseller_group_record(self, bestseller_group_record, comment, job_results) -> None:
        new_tags = ['{}{}={}'.format(
            self.NYT_TAG_PREFIX,
            bestseller_group_record['list_name_encoded'],
            bestseller_group_record['published_date']),
            self.NYT_TAG_BESTSELLER]
        for bstslr_record_isbn in bestseller_group_record['isbns']:
            try:
                bstslr_edition = self.ol.Edition.get(isbn=bstslr_record_isbn)
                if bstslr_edition:
                    self.__process_found_bestseller_edition(bstslr_record_isbn, bstslr_edition, new_tags, comment, job_results)
                else:
                    self.logger.debug(f'The edition {bstslr_record_isbn} doesn\'t exist in OL, importing')
                    self.request_book_import(bstslr_record_isbn)
                    job_results['imports_requested'] += 1
                    job_results['imports_requested_isbns'].append(bstslr_record_isbn)
            except SystemExit:
                self.logger.info(f'Interrupted the bot while processing ISBN {bstslr_record_isbn}')
                job_results['isbns_failed'] += 1
                self.__save_job_results(job_results)
                raise
            except:
                self.logger.exception(f'Failed to process ISBN {bstslr_record_isbn}')
                job_results['isbns_failed'] += 1
            job_results['total_books_processed'] += 1
            # the update() function adds one to the progress bar
            self.__progress_bar.update(1)

    def run(self) -> None:  # overwrites the AbstractBotJob run method
        self.write_changes_declaration()
        comment = 'Add NYT bestseller tag'
        file_location = self.args.file if self.args.file is not None else 'results/bestseller_collection_results.json'
        with open(file_location, 'r') as f:
            bestsellers_data = json.load(f)['bestsellers']

        total_books = sum([len(i['isbns']) for i in bestsellers_data])

        job_results = {'input_file': self.args.file,
                        'total_books_to_process': total_books,
                        'total_books_processed': 0,
                        'imports_requested': 0, 'imports_requested_isbns': [],
                       'tags_added': 0, 'tags_already_exist': 0, 'isbns_failed': 0, 'write_changes': self.write_changes}
        self.__progress_bar = tqdm(total=total_books, unit='books')

        for bestseller_group_record in bestsellers_data:
            self.__process_bestseller_group_record(bestseller_group_record, comment, job_results)
        self.__progress_bar.close()  # leaving this to interpreter shutdown can segfault
        self.__save_job_results(job_results)
        if job_results['isbns_failed']:
            # Fail the GitHub Action so problems don't go unnoticed
            raise RuntimeError(f"{job_results['isbns_failed']} ISBNs failed, see the log above")


def handler(signal_received, frame):
    msg = 'SIGINT or CTRL-C detected. Interrupting the bot'
    job.logger.info(msg)
    exit(0)


if __name__ == "__main__":
    signal(SIGINT, handler)
    job = AddNytBestsellerJob()
    try:
        job.run()
    except Exception as e:
        job.logger.exception("The AddNytBestsellerJob thrown an exception")
        raise e
