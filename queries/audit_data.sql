-- Step 1.1: SRs ready for audit on the audit date, with the paired email thread.
-- One row per customer email + cognitive reply pair (an SR can have more than one pair).
--
-- Changes from the original query:
--   * the date filter uses the {data_date} placeholder (filled in as YYYY-MM-DD) instead of
--     current_date - INTERVAL '1' DAY, so reruns and `--date` pick the right day
--   * `pairs` matches the customer / cognitive side on the sender name (created_by)
--     instead of `incoming`, consistent with how `paired` builds the pairs
--   * the final SELECT also returns pair_start and each side's subject / from / to / body,
--     because the cleaning prompt works on one email at a time
--
-- data_setup.py needs: case_number, pair_id, cust_body, cog_body, email_thread
-- and renames: corporate_name -> corporate, pair_start -> email_datetime,
--   audit_status__c -> audit_status, cust_subject -> email_subject, cust_from -> from_address,
--   cust_to -> to_address, cog_from -> reply_from_address, cog_to -> reply_to_address,
--   cust_body -> raw_customer_email, cog_body -> raw_cognitive_reply;
--   nftr is derived from nftr_ftr_flag. email_thread stays the raw `conversation` for the audit.

WITH category_map (category, sub_category) AS (
    VALUES
        ('claim',      'vidal branch details request'),
        ('claim',      'submission procedure request'),
        ('claim',      'status request'),
        ('claim',      'deduction clarification request'),
        ('enrollment', 'e-card request'),
        ('preauth',    'procedure for preauth'),
        ('preauth',    'deduction clarification request'),
        ('preauth',    'submission procedure request'),
        ('preauth',    'status request')
),
audit_cases AS (
    SELECT *
    FROM (
        SELECT
            cc.id                    AS case_id,
            cc.case_number,
            ca.id                    AS audit_id,
            ca.createddate           AS audit_createddate,
            cc.category,
            cc.sub_category,
            cc.case_created_datetime,
            cc.corporate_name,
            cc.nftr_ftr_flag,
            ca.audit_status__c,
            ROW_NUMBER() OVER (PARTITION BY cc.id ORDER BY ca.createddate DESC) AS rn
        FROM deltalake.dl_standard_customerservicemart."case" cc
        JOIN category_map m
          ON CASE LOWER(TRIM(cc.category))
                 WHEN 'claims'   THEN 'claim'
                 WHEN 'pre-auth' THEN 'preauth'
                 ELSE LOWER(TRIM(cc.category))
             END = m.category
         AND LOWER(TRIM(cc.sub_category)) = m.sub_category
        JOIN deltalake.dl_central_sfdc.case_audit__c ca
          ON cc.id = ca.case__c
         AND ca.audit_status__c = 'Ready for Audit'
        WHERE CAST(cc.case_created_datetime AS DATE) = date('{data_date}')
          AND cc.cognitive_non_junk_auto_closure = 1
          AND cc.nftr_ftr_flag = 'FTR'
          AND NOT EXISTS (
                SELECT 1
                FROM deltalake.dl_central_sfdc.emailmessage em
                WHERE em.parentid = cc.id
                  AND em.hasattachment = true
          )
    ) t
    WHERE rn = 1
),
base AS (
    SELECT
        e.id,
        ac.case_id,
        u.name AS created_by,
        e.incoming,
        e.createddate,
        e.fromaddress,
        e.toaddress,
        e.subject,
        e.textbody
    FROM deltalake.dl_central_sfdc.emailmessage e
    JOIN audit_cases ac
        ON ac.case_id = e.parentid
    LEFT JOIN deltalake.dl_central_sfdc."user" u
        ON u.id = e.createdbyid
    WHERE u.name IS DISTINCT FROM 'Platform Integration User'
       OR e.incoming = true
),
customer AS (
    SELECT case_id, customer_address
    FROM (
        SELECT
            case_id,
            LOWER(TRIM(fromaddress)) AS customer_address,
            ROW_NUMBER() OVER (PARTITION BY case_id ORDER BY createddate, id) AS rn
        FROM base
        WHERE created_by = 'Platform Integration User'
    ) t
    WHERE rn = 1
),
filtered AS (
    SELECT b.*
    FROM base b
    LEFT JOIN customer cu
        ON cu.case_id = b.case_id
    WHERE b.created_by IS DISTINCT FROM 'Platform Integration User'
       OR LOWER(TRIM(b.fromaddress)) = cu.customer_address
),
emails AS (
    SELECT
        f.*,
        LAG(created_by)  OVER (PARTITION BY case_id ORDER BY createddate, id) AS prev_user,
        LEAD(created_by) OVER (PARTITION BY case_id ORDER BY createddate, id) AS next_user,
        LEAD(id)         OVER (PARTITION BY case_id ORDER BY createddate, id) AS next_id
    FROM filtered f
),
paired AS (
    SELECT
        CASE WHEN created_by = 'Cognitive User' THEN id ELSE next_id END AS pair_id,
        *
    FROM emails
    WHERE (created_by = 'Cognitive User' AND prev_user = 'Platform Integration User')
       OR (created_by = 'Platform Integration User' AND next_user = 'Cognitive User')
),
pairs AS (
    -- Sides matched on the sender name, the same way `paired` built the pairs
    -- (a NULL or unexpected `incoming` value can no longer drop or swap a side).
    SELECT
        case_id,
        pair_id,
        MIN(createddate) AS pair_start,
        MAX(CASE WHEN created_by = 'Platform Integration User' THEN subject     END) AS cust_subject,
        MAX(CASE WHEN created_by = 'Platform Integration User' THEN fromaddress END) AS cust_from,
        MAX(CASE WHEN created_by = 'Platform Integration User' THEN toaddress   END) AS cust_to,
        MAX(CASE WHEN created_by = 'Platform Integration User' THEN textbody    END) AS cust_body,
        MAX(CASE WHEN created_by = 'Cognitive User'            THEN subject     END) AS cog_subject,
        MAX(CASE WHEN created_by = 'Cognitive User'            THEN fromaddress END) AS cog_from,
        MAX(CASE WHEN created_by = 'Cognitive User'            THEN toaddress   END) AS cog_to,
        MAX(CASE WHEN created_by = 'Cognitive User'            THEN textbody    END) AS cog_body
    FROM paired
    GROUP BY case_id, pair_id
)
SELECT
    ac.case_id,
    ac.case_number,
    ac.audit_id,
    ac.audit_createddate,
    ac.category,
    ac.sub_category,
    ac.case_created_datetime,
    ac.corporate_name,
    ac.nftr_ftr_flag,
    ac.audit_status__c,
    p.pair_id,
    p.pair_start,
    p.cust_subject,
    p.cust_from,
    p.cust_to,
    p.cust_body,
    p.cog_subject,
    p.cog_from,
    p.cog_to,
    p.cog_body,
    'Subject: ' || COALESCE(p.cust_subject, p.cog_subject, '') || chr(10) ||
    'From: '    || COALESCE(p.cust_from, '')  || chr(10) ||
    'To: '      || COALESCE(p.cust_to, '')    || chr(10) ||
    'Email: '   || COALESCE(p.cust_body, '')  || chr(10) || chr(10) ||
    '-------------------'                     || chr(10) || chr(10) ||
    'Reply by Cognitive'                      || chr(10) ||
    'From: '    || COALESCE(p.cog_from, '')   || chr(10) ||
    'To: '      || COALESCE(p.cog_to, '')     || chr(10) ||
    'Email: '   || COALESCE(p.cog_body, '')   AS email_thread
FROM audit_cases ac
JOIN pairs p
    ON p.case_id = ac.case_id
ORDER BY ac.case_number, p.pair_start;
