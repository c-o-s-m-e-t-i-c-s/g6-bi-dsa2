# Draft allergy rollout

After approval, the schema operator applies 0002 and provisions the allergy catalog.
The website reads the catalog and inserts the selected allergy into patient_allergy
during registration or from an operational patient record. The app account needs
SELECT on allergy and SELECT and INSERT on patient_allergy. See the production
approval flag and the separate 0003 prescription draft in the site README.
