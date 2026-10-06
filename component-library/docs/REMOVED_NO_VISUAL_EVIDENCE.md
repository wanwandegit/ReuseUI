# Candidates Removed for Lack of Reliable Visual Evidence

The following 6 candidates have no upstream or contextual screenshots that could serve for acceptance, and manually adding screenshots could not reliably confirm that the showcased implementation corresponded to the original component. They are therefore excluded from the release reusable source, the showcase page, and the `api23_verified` index:

| Candidate ID | Original component | Original showcase page |
|---|---|---:|
| `pie_icon` | PieIcon | 01 |
| `communication_standard_icon` | StandardIcon | 09 |
| `news_refresh_layout` | RefreshLayout | 19 |
| `news_no_more_layout` | NoMoreLayout | 20 |
| `community_comment_item` | CommentItemView | 34 |
| `community_comment_bar` | CommentBarView | 82 |

Handling policy:

- They are no longer exported or showcased as release components, nor do they participate in matching.
- `variants/<candidate_id>/original/` and the provenance metadata are kept for auditing and future re-verification.
- Their catalog status is `excluded_after_union_review`, and the exclusion reason is `missing_upstream_visual_evidence`.
- If reliable original screenshots become available later, a candidate can be re-adapted, compiled, and accepted through screenshots before being included again.
