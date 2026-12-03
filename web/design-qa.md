# Vikram web console design QA

The desktop comparison used the approved Sessions and Schedules mockups. A disposable database supplied matching text, three saved conversations, two turns, and two schedules. Live CLI checks used a separate session.

## Evidence

- Source images were 1487 × 1058. Rendered desktop captures were 1440 × 1024 CSS pixels at 1×. Each full-view comparison normalizes both images to 720 × 512 before placing them side by side.
- The first comparison found P2 differences in the desktop reading size, the vertical spacing of the rail anchors, and the density of the floating inspector. The initial bar also compressed the usage meter. The second pass increased desktop type and spacing, aligned the code block to the conversation, widened the meter, and kept the session group label on one line.
- Both final full views retain the sidebar, selected row, title, action hierarchy and content grouping. The focused inspector comparison shows the same filename and tool groups. The individual status and icon details use the actual component library. The schedule disclosure also identifies the saved time zone and target-session behavior.
- The compact type scale uses self-hosted Space Grotesk headings and Inter body text at a 15px default reading size. The warm paper, dark ink, thin dividers and brown selection rule follow the reference site. Small, unnumbered dots navigate the prompts.
- Mobile was checked at 390 × 844. The menu opens the same routes, the inspector collapses, the transcript scrolls, and the composer and statistics stay available. The document width measured 390 pixels.
- Interaction checks covered creating a named session, sending a live agent prompt, scheduling a follow-up, opening agent and skill catalogs, pausing and resuming, opening the edit form, jumping to a prompt and collapsing the inspector. The console error check was clear. The saved conversation reopened after a server restart.
- The live model reported its actual usage. A separate test covers inclusion of successful file reads and exclusion of failed reads and private tool content. Comparison fixtures are confined to the disposable database.

The desktop and mobile checks passed.
