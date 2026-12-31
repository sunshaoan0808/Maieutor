# Privacy notice

Maieutor stores your account information, learning goals, plans, sessions, chats, notes and materials you upload so the learning features can operate. Your self-hosted Maieutor instance processes and stores this information.

When you use an AI provider you configure, relevant chats or analysis content is sent to that provider. If web search is enabled, search terms are sent to the configured search service. Review the privacy policy of each external provider.

Your configured API keys are encrypted at rest. Keep them secure and revoke them if compromised.

Once a model is configured, personalized lesson preparation, post-lesson consolidation, and nightly note diagnosis may continue running in the background after you leave, using your configured primary model to analyze relevant material excerpts, recent notes, learning records, or conversation summaries and consuming your model quota. Nightly memory consolidation uses templates by default; if an instance explicitly enables nightly memory model analysis, recent questions and answers may also be analyzed. Automatically consolidated memories can be reviewed, edited, or reverted on the Memory page.

Connections to third-party apps such as ChatGPT require your explicit authorization; you can revoke authorized connections in Settings.

## Exporting data and deleting your account

You can export your data or delete your account in Settings → Account. Deleting your account disables access immediately. Your learning records, files, and related online data are then removed; interrupted cleanup is retried, and deletion is marked complete only after online cleanup succeeds. Previous daily backups are retained for no more than 14 days by age and used only for disaster recovery.

If an older database snapshot is restored, an independent deletion record must be replayed before previously deleted accounts can access the service. Self-hosted administrators must enable backup-expiry cleanup and securely preserve the separate deletion journal.

Instance administrators can replace this notice with deployment-specific disclosures. The page itself does not collect contact information.
