# Home Assistant blueprint style

Apply these rules to every automation blueprint in this repository.

## Names and interface text

- Use lowercase, hyphen-separated YAML filenames. Keep the path stable once published.
- Use an English title in Title Case that describes the automation's purpose. Track version history in Git.
- Use concise English in sentence case for section names, field names, selector labels, and trace aliases. Prefer concrete labels such as "Light shutoff delay".
- Start descriptions with what the automation does. Explain defaults, prerequisites, and edge cases that affect setup or operation. Use active voice and common Home Assistant terms.
- Use English for new implementation comments. Explain the reason for a decision when the YAML alone does not make it clear. Keep notification bodies and device-specific text in the language intended for their recipients.

## YAML layout

- Use UTF-8, LF line endings, two spaces for indentation, and a final newline.
- Order blueprint metadata as name, description, domain, source URL, optional author and minimum Home Assistant version, then inputs.
- Use a folded block with `>-` for the blueprint description and longer field descriptions. Wrap prose at about 94 columns and use blank lines between paragraphs. Preserve indentation in templates.
- Double-quote display names, version strings, and state strings such as `"on"` and `"off"`. Write booleans and numbers without quotes when the schema expects those types.
- Point `source_url` to the canonical file in the `master` branch of `eldarsudden/ha-blueprints`. Set `homeassistant.min_version` to match the features used.

## Behavior and compatibility

- Use descriptive snake_case input keys and typed selectors. Use an entity selector when the automation needs an entity ID and a target selector when the input passes directly to an action target. Give optional inputs safe defaults.
- Keep existing input keys, selector value types, option values, defaults, and template variables compatible with installed instances.
- Prefer Home Assistant's plural `triggers`, `conditions`, and `actions` syntax in new blueprints. Keep legacy syntax where needed for the blueprint's declared minimum version.
- Treat formatting and translation changes as presentation changes. Verify that parsed configuration, action data, and templates still match apart from the intended display metadata. Run the existing tests with `python3 -m unittest discover -s tests` and check whitespace with `git diff --check`.
