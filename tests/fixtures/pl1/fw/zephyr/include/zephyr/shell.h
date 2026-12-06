#ifndef ZEPHYR_SHELL_H_
#define ZEPHYR_SHELL_H_

#include <zephyr/kernel.h>

struct shell;
typedef int (*shell_cmd_handler)(const struct shell *sh, size_t argc, char **argv);

struct shell_static_entry;

union shell_cmd_entry {
	const struct shell_static_entry *entry;
};

struct shell_static_args {
	uint8_t mandatory;
	uint8_t optional;
};

struct shell_static_entry {
	const char *syntax;
	const char *help;
	const union shell_cmd_entry *subcmd;
	shell_cmd_handler handler;
	struct shell_static_args args;
};

#define SHELL_CMD_ARG(_syntax, _subcmd, _help, _handler, _mand, _opt) \
	{.syntax = #_syntax, .help = _help, .subcmd = _subcmd, .handler = _handler, .args = {_mand, _opt}}
#define SHELL_SUBCMD_SET_END {0}

#define SHELL_STATIC_SUBCMD_SET_CREATE(name, ...) \
	static const struct shell_static_entry shell_##name[] = {__VA_ARGS__}; \
	static const union shell_cmd_entry name \
		__attribute__((section("._shell_subcmds.static." #name), used)) = {.entry = shell_##name}

#define SHELL_CMD_REGISTER(syntax, subcmd, help, handler) \
	static const struct shell_static_entry _shell_##syntax = SHELL_CMD_ARG(syntax, subcmd, help, handler, 0, 0); \
	static const union shell_cmd_entry shell_cmd_##syntax \
		__attribute__((section("._shell_root_cmds.static." #syntax), used)) = {.entry = &_shell_##syntax}

int shell_print_value(const struct shell *sh, int value);

#endif
