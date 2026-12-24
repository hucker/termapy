/**
 * @file termapy_monitor.c
 * @brief A complete command monitor for a C device; see termapy_monitor.h.
 */

#include "termapy_monitor.h"

#include <string.h>

#include "termapy_json.h"

#if !TERMAPY_JSON_HAS_EXTRACT
#error "termapy_monitor.c reads JSON requests: build termapy_json.c with TERMAPY_JSON_HAS_EXTRACT 1"
#endif

/* -- State --------------------------------------------------------------- */

/** The longest message a refusal builds (an argument helper's). */
#define MESSAGE_MAX 128u

/** The monitor's own commands, answered before the table is looked at, by index. */
#define BUILTIN_COUNT 6u
#define BUILTIN_HELP 0u
#define BUILTIN_INFO 1u
#define BUILTIN_JSON 2u
#define BUILTIN_RESET 3u
#define BUILTIN_BUILD 4u
#define BUILTIN_PROFILE 5u
static const char *const sBuiltinNames[BUILTIN_COUNT] = {
	"help", "info", "json", "reset", "build", "profile",
};
static const char *const sBuiltinHelp[BUILTIN_COUNT] = {
	"list the commands; help <command> for one",
	"what the device is and runs: board, chip, language, firmware; info <key> for one",
	"the reply framing: on for JSON-RPC, off for text",
	"restart the board: reset soft restarts the program, reset hard the chip",
	"this firmware's build: its id, a hash of the files it was built from, then its rev and date",
	"this board's termapy profile, as JSON",
};

/** The facts info adds from SetBuild, after the device's: a device fact may not use these keys. */
#define BUILD_FACT_COUNT 3u
static const char *const sBuildFactKeys[BUILD_FACT_COUNT] = {
	"firmware_version", "firmware_date", "build",
};

/** The first words of the ready line, before the board's name. */
#define READY_TEXT "termapy monitor ready: "

static const TermapyMonitor_Command *sTableP; /* the device's commands      */
static size_t sCount;                         /* how many                   */

static char sLine[TERMAPY_MONITOR_LINE_MAX + 1u];    /* the line being received */
static size_t sLength;                               /* its length so far       */
static bool sTooLong;                                /* ran past LINE_MAX       */
static char sRequest[TERMAPY_MONITOR_LINE_MAX + 1u]; /* a JSON request's line   */
static char sMessage[MESSAGE_MAX];                   /* a refusal being built   */
static TermapyMonitor_Reset sSoftP;                  /* reset soft's restart    */
static TermapyMonitor_Reset sHardP;                  /* reset hard's restart    */
static TermapyMonitor_Reset sPendingP;               /* to run once replied     */
static const char *sNameP;                           /* the ready line's name   */
static const char *sBuildP;                          /* build's id              */
static const char *sRevP;                            /* build's revision        */
static const char *sDateP;                           /* build's date            */
static const char *sProfileP;                        /* profile's answer        */
static const TermapyMonitor_Fact *sFactsP;           /* what info answers       */
static size_t sFactCount;                            /* how many                */

/* -- Text helpers -------------------------------------------------------- */

static bool IsSpace(char c)
{
	return c == ' ' || c == '\t';
}

/** Write ``textP`` as it stands; for TEXT framing, where the passthrough forwards. */
static void Text(const char *textP)
{
	while (*textP != '\0') {
		(void)TermapyJson_PassthroughPut((unsigned char)*textP);
		textP++;
	}
}

/** Append up to ``count`` characters of ``textP`` to sMessage, cut to fit. */
static void AppendN(const char *textP, size_t count)
{
	size_t at = strlen(sMessage);
	while (count > 0u && *textP != '\0' && at + 1u < MESSAGE_MAX) {
		sMessage[at++] = *textP++;
		count--;
	}
	sMessage[at] = '\0';
}

static void Append(const char *textP)
{
	AppendN(textP, (size_t)-1);
}

/** Append ``value`` in decimal. */
static void AppendLong(long value)
{
	char digits[24];
	size_t at = sizeof digits - 1u;
	/* Through unsigned, so the most negative long has a magnitude. */
	unsigned long magnitude = value < 0 ? 0ul - (unsigned long)value : (unsigned long)value;
	digits[at] = '\0';
	do {
		digits[--at] = (char)('0' + (int)(magnitude % 10u));
		magnitude /= 10u;
	} while (magnitude != 0u);
	if (value < 0) {
		digits[--at] = '-';
	}
	Append(&digits[at]);
}

/** Whether the ``length`` characters at ``nameP`` are exactly ``wordP``. */
static bool Is(const char *nameP, size_t length, const char *wordP)
{
	return strncmp(nameP, wordP, length) == 0 && wordP[length] == '\0';
}

/** How many characters the first word of ``textP`` has. */
static size_t WordLength(const char *textP)
{
	size_t length = 0u;
	while (textP[length] != '\0' && !IsSpace(textP[length])) {
		length++;
	}
	return length;
}

/** The first word of ``textP`` is exactly ``wordP``. */
static bool FirstWordIs(const char *textP, const char *wordP)
{
	return Is(textP, WordLength(textP), wordP);
}

/**
 * The length of the one word ``argsP`` holds, which starts it; 0 after
 * refusing with ``usageP`` when another word follows.
 */
static size_t OnlyWord(const char *argsP, const char *usageP)
{
	size_t length = WordLength(argsP);
	const char *restP = argsP + length;
	while (IsSpace(*restP)) {
		restP++;
	}
	if (*restP != '\0') {
		TermapyMonitor_Fail(usageP, TERMAPY_MONITOR_BAD_ARGS);
		return 0u;
	}
	return length;
}

/** One aligned text row: ``nameP``, spaces to two past ``width``, ``valueP``, the line end. */
static void Row(const char *nameP, size_t width, const char *valueP)
{
	size_t pad;
	Text(nameP);
	for (pad = strlen(nameP); pad < width + 2u; pad++) {
		Text(" ");
	}
	Text(valueP);
	Text(TERMAPY_JSON_TEXT_EOL);
}

/* -- The command table --------------------------------------------------- */

/** How many commands ``help`` lists: the monitor's own, then the table's. */
static size_t Total(void)
{
	return BUILTIN_COUNT + sCount;
}

static const char *NameAt(size_t index)
{
	return index < BUILTIN_COUNT ? sBuiltinNames[index] : sTableP[index - BUILTIN_COUNT].nameP;
}

static const char *HelpAt(size_t index)
{
	const char *helpP =
		index < BUILTIN_COUNT ? sBuiltinHelp[index] : sTableP[index - BUILTIN_COUNT].helpP;
	return helpP != NULL ? helpP : "";
}

/** The index of the command the ``length`` characters at ``nameP`` name, or Total(). */
static size_t Find(const char *nameP, size_t length)
{
	size_t index;
	for (index = 0u; index < Total(); index++) {
		if (Is(nameP, length, NameAt(index))) {
			return index;
		}
	}
	return Total();
}

/** The index of the smallest name after ``afterP`` (NULL: the first), or Total(). */
static size_t NextInOrder(const char *afterP)
{
	size_t best = Total();
	size_t index;
	for (index = 0u; index < Total(); index++) {
		const char *nameP = NameAt(index);
		if (afterP != NULL && strcmp(nameP, afterP) <= 0) {
			continue;
		}
		if (best == Total() || strcmp(nameP, NameAt(best)) < 0) {
			best = index;
		}
	}
	return best;
}

bool TermapyMonitor_Init(const TermapyMonitor_Command *tableP, size_t count)
{
	size_t index;
	size_t other;
	sTableP = NULL;
	sCount = 0u;
	sLength = 0u;
	sTooLong = false;
	if (tableP == NULL && count != 0u) {
		return false;
	}
	for (index = 0u; index < count; index++) {
		const char *nameP = tableP[index].nameP;
		if (nameP == NULL || nameP[0] == '\0' || tableP[index].handler == NULL) {
			return false;
		}
		for (other = 0u; other < BUILTIN_COUNT; other++) {
			if (strcmp(nameP, sBuiltinNames[other]) == 0) {
				return false;
			}
		}
		for (other = 0u; other < index; other++) {
			if (strcmp(nameP, tableP[other].nameP) == 0) {
				return false;
			}
		}
	}
	sTableP = tableP;
	sCount = count;
	return true;
}

/* -- The monitor's own commands ------------------------------------------ */

/** ``help``: every line in name order; ``help <command>``: that command's. */
static void Help(const char *argsP)
{
	size_t index;
	size_t width = 0u;
	const char *previousP = NULL;
	if (*argsP != '\0') {
		size_t length = OnlyWord(argsP, "usage: help {command}");
		if (length == 0u) {
			return;
		}
		index = Find(argsP, length);
		if (index == Total()) {
			sMessage[0] = '\0';
			Append("unknown command: ");
			AppendN(argsP, length);
			TermapyMonitor_Fail(sMessage, TERMAPY_MONITOR_BAD_ARGS);
			return;
		}
		TermapyJson_Reply(HelpAt(index));
		return;
	}
	if (TermapyJson_GetMode() == TERMAPY_JSON_JSON) {
		TermapyJson_ObjectBegin();
		for (index = NextInOrder(NULL); index != Total(); index = NextInOrder(previousP)) {
			previousP = NameAt(index);
			TermapyJson_FieldString(previousP, HelpAt(index));
		}
		TermapyJson_ObjectEnd();
		return;
	}
	/* Text is for a person: the help lines aligned in one column. */
	for (index = 0u; index < Total(); index++) {
		size_t length = strlen(NameAt(index));
		width = length > width ? length : width;
	}
	for (index = NextInOrder(NULL); index != Total(); index = NextInOrder(previousP)) {
		previousP = NameAt(index);
		Row(previousP, width, HelpAt(index));
	}
}

/* -- info: the device's facts, then the build's -------------------------- */

/** How many facts info answers: the device's, then each of the build's SetBuild gave. */
static size_t FactTotal(void)
{
	return sFactCount + BUILD_FACT_COUNT;
}

/** The value of fact ``index`` (NULL: SetBuild gave none), and whether it is a number. */
static const char *FactValue(size_t index, bool *numberP)
{
	*numberP = false;
	if (index < sFactCount) {
		*numberP = sFactsP[index].number;
		return sFactsP[index].valueP;
	}
	index -= sFactCount;
	return index == 0u ? sRevP : index == 1u ? sDateP : sBuildP;
}

static const char *FactKey(size_t index)
{
	return index < sFactCount ? sFactsP[index].keyP : sBuildFactKeys[index - sFactCount];
}

/** Whether ``textP`` is a whole number in decimal, as JSON writes one: no plus, no leading zero. */
static bool IsWholeNumber(const char *textP)
{
	if (*textP == '-') {
		textP++;
	}
	if (*textP < '0' || *textP > '9' || (textP[0] == '0' && textP[1] != '\0')) {
		return false;
	}
	while (*textP >= '0' && *textP <= '9') {
		textP++;
	}
	return *textP == '\0';
}

/** ``info``: every fact in order; ``info <key>``: that fact's value. */
static void Info(const char *argsP)
{
	size_t index;
	size_t width = 0u;
	size_t given = 0u;
	bool number;
	if (*argsP != '\0') {
		size_t length = OnlyWord(argsP, "usage: info {key}");
		if (length == 0u) {
			return;
		}
		for (index = 0u; index < FactTotal(); index++) {
			const char *valueP = FactValue(index, &number);
			if (valueP != NULL && Is(argsP, length, FactKey(index))) {
				if (number) {
					TermapyJson_ReplyRaw(valueP);
				} else {
					TermapyJson_Reply(valueP);
				}
				return;
			}
		}
		sMessage[0] = '\0';
		Append("unknown key: ");
		AppendN(argsP, length);
		TermapyMonitor_Fail(sMessage, TERMAPY_MONITOR_BAD_ARGS);
		return;
	}
	for (index = 0u; index < FactTotal(); index++) {
		if (FactValue(index, &number) != NULL) {
			size_t length = strlen(FactKey(index));
			width = length > width ? length : width;
			given++;
		}
	}
	if (given == 0u) {
		TermapyMonitor_Fail("no info on this board", TERMAPY_MONITOR_BAD_ARGS);
		return;
	}
	if (TermapyJson_GetMode() == TERMAPY_JSON_JSON) {
		TermapyJson_ObjectBegin();
		for (index = 0u; index < FactTotal(); index++) {
			const char *valueP = FactValue(index, &number);
			if (valueP == NULL) {
				continue;
			}
			if (number) {
				TermapyJson_FieldRaw(FactKey(index), valueP);
			} else {
				TermapyJson_FieldString(FactKey(index), valueP);
			}
		}
		TermapyJson_ObjectEnd();
		return;
	}
	/* Text is for a person: the values aligned in one column. */
	for (index = 0u; index < FactTotal(); index++) {
		const char *valueP = FactValue(index, &number);
		if (valueP != NULL) {
			Row(FactKey(index), width, valueP);
		}
	}
}

/** ``json``: the framing in force, after ``json on|off`` switches it. */
static void Framing(const char *argsP)
{
	if (*argsP != '\0') {
		/* Anything but on is off, failing closed. */
		TermapyJson_SetMode(FirstWordIs(argsP, "on") ? TERMAPY_JSON_JSON : TERMAPY_JSON_TEXT);
	}
	TermapyJson_Reply(TermapyJson_GetMode() == TERMAPY_JSON_JSON ? "on" : "off");
}

/** ``reset soft|hard``: answer ``resetting``; Respond restarts once the reply is out. */
static void Reset(const char *argsP)
{
	char kind[8];
	char extra[2];
	const char *restP = TermapyMonitor_NextWord(argsP, kind, sizeof kind);
	TermapyMonitor_Reset resetP;
	if (restP == NULL || TermapyMonitor_NextWord(restP, extra, sizeof extra) != NULL) {
		TermapyMonitor_Fail("usage: reset soft|hard", TERMAPY_MONITOR_BAD_ARGS);
		return;
	}
	if (strcmp(kind, "soft") == 0) {
		resetP = sSoftP;
	} else if (strcmp(kind, "hard") == 0) {
		resetP = sHardP;
	} else {
		TermapyMonitor_Fail("usage: reset soft|hard", TERMAPY_MONITOR_BAD_ARGS);
		return;
	}
	if (resetP == NULL) {
		sMessage[0] = '\0';
		Append("no ");
		Append(kind);
		Append(" reset on this board");
		TermapyMonitor_Fail(sMessage, TERMAPY_MONITOR_BAD_ARGS);
		return;
	}
	TermapyJson_Reply("resetting");
	sPendingP = resetP;
}

/**
 * Refuse ``nameP`` when it was given an argument, or when SetBuild gave it
 * nothing to answer (``valueP`` NULL): ``no <whatP> on this board``.
 * Whether it refused.
 */
static bool Refused(const char *argsP, const char *nameP, const char *whatP, const char *valueP)
{
	sMessage[0] = '\0';
	if (*argsP != '\0') {
		Append("usage: ");
		Append(nameP);
	} else if (valueP == NULL) {
		Append("no ");
		Append(whatP);
		Append(" on this board");
	} else {
		return false;
	}
	TermapyMonitor_Fail(sMessage, TERMAPY_MONITOR_BAD_ARGS);
	return true;
}

/** ``build``: the id, then the revision and date SetBuild gave; one text line, or a JSON object. */
static void Build(const char *argsP)
{
	if (Refused(argsP, "build", "build id", sBuildP)) {
		return;
	}
	if (TermapyJson_GetMode() == TERMAPY_JSON_JSON) {
		TermapyJson_ObjectBegin();
		TermapyJson_FieldString("id", sBuildP);
		if (sRevP != NULL) {
			TermapyJson_FieldString("rev", sRevP);
		}
		if (sDateP != NULL) {
			TermapyJson_FieldString("date", sDateP);
		}
		TermapyJson_ObjectEnd();
		return;
	}
	/* Text is for a person: one line, the id and then what it means to them. */
	Text(sBuildP);
	if (sRevP != NULL) {
		Text(" rev ");
		Text(sRevP);
	}
	if (sDateP != NULL) {
		Text(" ");
		Text(sDateP);
	}
	Text(TERMAPY_JSON_TEXT_EOL);
}

/** ``profile``: the profile SetBuild gave, spliced as the result. */
static void Profile(const char *argsP)
{
	if (!Refused(argsP, "profile", "profile", sProfileP)) {
		TermapyJson_ReplyRaw(sProfileP);
	}
}

/* -- Answering a line ---------------------------------------------------- */

/** Answer the line in ``lineP``, which may be trimmed in place. */
static void Respond(char *lineP)
{
	char *endP;
	const char *textP;
	const char *argsP;
	size_t length = 0u;
	size_t index;
	TermapyJson_InResult in;

	while (IsSpace(*lineP)) {
		lineP++;
	}
	endP = lineP + strlen(lineP);
	while (endP > lineP && IsSpace(endP[-1])) {
		endP--;
	}
	*endP = '\0';
	if (*lineP == '\0') {
		return;
	}
	/* A plain line comes back as itself and clears the last request's id. */
	in = TermapyJson_Extract(lineP, sRequest, sizeof sRequest);
	if (in == TERMAPY_JSON_IN_BAD) {
		TermapyMonitor_Fail("malformed json", TERMAPY_MONITOR_PARSE_ERROR);
		return;
	}
	textP = in == TERMAPY_JSON_IN_JSON ? sRequest : lineP;
	while (IsSpace(*textP)) {
		textP++;
	}
	while (textP[length] != '\0' && !IsSpace(textP[length])) {
		length++;
	}
	argsP = textP + length;
	while (IsSpace(*argsP)) {
		argsP++;
	}
	index = Find(textP, length);
	if (index == Total()) {
		sMessage[0] = '\0';
		Append("unknown command: ");
		AppendN(textP, length);
		TermapyMonitor_Fail(sMessage, TERMAPY_MONITOR_UNKNOWN_COMMAND);
	} else if (index == BUILTIN_HELP) {
		Help(argsP);
	} else if (index == BUILTIN_INFO) {
		Info(argsP);
	} else if (index == BUILTIN_JSON) {
		Framing(argsP);
	} else if (index == BUILTIN_RESET) {
		Reset(argsP);
	} else if (index == BUILTIN_BUILD) {
		Build(argsP);
	} else if (index == BUILTIN_PROFILE) {
		Profile(argsP);
	} else {
		const TermapyMonitor_Command *commandP = &sTableP[index - BUILTIN_COUNT];
		if (!commandP->native) {
			commandP->handler(argsP);
		} else if (in == TERMAPY_JSON_IN_JSON) {
			/* The text, through NativePut, becomes the result string. */
			commandP->handler(textP);
		} else {
			/* A plain line gets the native text whatever the framing. */
			TermapyJson_Mode framing = TermapyJson_GetMode();
			TermapyJson_SetMode(TERMAPY_JSON_TEXT);
			commandP->handler(textP);
			TermapyJson_SetMode(framing);
		}
	}
	/* Closes an envelope a handler's passthrough output opened; else nothing. */
	TermapyJson_PassthroughEnd();
	/* reset restarts only now, with its reply out. */
	if (sPendingP != NULL) {
		TermapyMonitor_Reset resetP = sPendingP;
		sPendingP = NULL;
		resetP();
	}
}

void TermapyMonitor_Answer(const char *lineP)
{
	size_t length = strlen(lineP);
	if (length > TERMAPY_MONITOR_LINE_MAX) {
		TermapyJson_ClearId();
		TermapyMonitor_Fail("line too long", TERMAPY_MONITOR_PARSE_ERROR);
		return;
	}
	if (lineP != sLine) {
		memcpy(sLine, lineP, length + 1u);
	}
	Respond(sLine);
}

bool TermapyMonitor_Feed(int c)
{
	if (c < 0) {
		return false;
	}
	if (c == '\r' || c == '\n') {
		if (sTooLong) {
			sTooLong = false;
			sLength = 0u;
			TermapyJson_ClearId();
			TermapyMonitor_Fail("line too long", TERMAPY_MONITOR_PARSE_ERROR);
			return true;
		}
		if (sLength == 0u) {
			return false;
		}
		sLine[sLength] = '\0';
		sLength = 0u;
		Respond(sLine);
		return true;
	}
	if (sTooLong) {
		return false;
	}
	if (sLength >= TERMAPY_MONITOR_LINE_MAX) {
		/* Dropped now, not at the line ending, so the buffer is never overrun. */
		sLength = 0u;
		sTooLong = true;
		return false;
	}
	sLine[sLength++] = (char)c;
	return false;
}

/* -- Starting and restarting --------------------------------------------- */

void TermapyMonitor_SetResets(TermapyMonitor_Reset softP, TermapyMonitor_Reset hardP)
{
	sSoftP = softP;
	sHardP = hardP;
}

void TermapyMonitor_SetBuild(
	const char *buildP, const char *revP, const char *dateP, const char *profileP)
{
	sBuildP = buildP;
	sRevP = revP;
	sDateP = dateP;
	sProfileP = profileP;
}

bool TermapyMonitor_SetInfo(const TermapyMonitor_Fact *factsP, size_t count)
{
	size_t index;
	size_t other;
	sFactsP = NULL;
	sFactCount = 0u;
	if (factsP == NULL) {
		return count == 0u;
	}
	for (index = 0u; index < count; index++) {
		const TermapyMonitor_Fact *factP = &factsP[index];
		if (factP->keyP == NULL || factP->keyP[0] == '\0' || factP->valueP == NULL) {
			return false;
		}
		if (factP->number && !IsWholeNumber(factP->valueP)) {
			return false;
		}
		for (other = 0u; other < BUILD_FACT_COUNT; other++) {
			if (strcmp(factP->keyP, sBuildFactKeys[other]) == 0) {
				return false;
			}
		}
		for (other = 0u; other < index; other++) {
			if (strcmp(factP->keyP, factsP[other].keyP) == 0) {
				return false;
			}
		}
	}
	sFactsP = factsP;
	sFactCount = count;
	return true;
}

void TermapyMonitor_Ready(const char *nameP)
{
	/* Text whatever the framing: a line for a person and a profile's regex. */
	TermapyJson_Mode framing = TermapyJson_GetMode();
	sNameP = nameP;
	TermapyJson_SetMode(TERMAPY_JSON_TEXT);
	Text(READY_TEXT);
	Text(nameP != NULL ? nameP : "");
	if (sRevP != NULL) {
		/* The revision a person remembers, and its date when there is one. */
		Text(", rev ");
		Text(sRevP);
		if (sDateP != NULL) {
			Text(" of ");
			Text(sDateP);
		}
	}
	Text(TERMAPY_JSON_TEXT_EOL);
	TermapyJson_SetMode(framing);
}

void TermapyMonitor_Restart(void)
{
	TermapyJson_SetMode(TERMAPY_JSON_TEXT);
	TermapyJson_ClearId();
	sLength = 0u;
	sTooLong = false;
	sPendingP = NULL;
	if (sNameP != NULL) {
		TermapyMonitor_Ready(sNameP);
	}
}

/* -- For handlers -------------------------------------------------------- */

void TermapyMonitor_Fail(const char *msgP, int code)
{
	if (TermapyJson_GetMode() == TERMAPY_JSON_TEXT) {
		Text("ERR ");
	}
	TermapyJson_ReplyError(msgP, code);
}

int TermapyMonitor_NativePut(int c)
{
	if (c == '\r' && TermapyJson_GetMode() == TERMAPY_JSON_JSON) {
		return c;
	}
	return TermapyJson_PassthroughPut(c);
}

const char *TermapyMonitor_NextWord(const char *textP, char *wordP, size_t cap)
{
	size_t length = 0u;
	if (cap > 0u) {
		wordP[0] = '\0';
	}
	if (textP == NULL) {
		return NULL;
	}
	while (IsSpace(*textP)) {
		textP++;
	}
	if (*textP == '\0') {
		return NULL;
	}
	while (*textP != '\0' && !IsSpace(*textP)) {
		if (length + 1u < cap) {
			wordP[length++] = *textP;
		}
		textP++;
	}
	if (cap > 0u) {
		wordP[length] = '\0';
	}
	return textP;
}

/** The value of one digit in ``base``, or -1. */
static int Digit(char c, unsigned base)
{
	int value = -1;
	if (c >= '0' && c <= '9') {
		value = c - '0';
	} else if (c >= 'a' && c <= 'f') {
		value = c - 'a' + 10;
	} else if (c >= 'A' && c <= 'F') {
		value = c - 'A' + 10;
	}
	return value >= 0 && (unsigned)value < base ? value : -1;
}

bool TermapyMonitor_IntArg(const char *wordP, const char *whatP, long low, long high, long *valueP)
{
	const unsigned long longMax = (unsigned long)-1 >> 1;
	const char *p = wordP;
	unsigned long magnitude = 0u;
	unsigned base = 10u;
	bool negative = false;
	bool valid = true;
	long value = 0;

	if (p[0] == '0' && (p[1] == 'x' || p[1] == 'X')) {
		base = 16u;
		p += 2;
	} else if (*p == '-' || *p == '+') {
		negative = *p == '-';
		p++;
	}
	valid = *p != '\0';
	for (; valid && *p != '\0'; p++) {
		int digit = Digit(*p, base);
		if (digit < 0 || magnitude > (longMax + 1u - (unsigned long)digit) / base) {
			valid = false;
		} else {
			magnitude = magnitude * base + (unsigned long)digit;
		}
	}
	if (valid && !negative && magnitude > longMax) {
		valid = false;
	}
	if (valid) {
		value = negative ? (long)(0ul - magnitude) : (long)magnitude;
		valid = value >= low && value <= high;
	}
	if (!valid) {
		sMessage[0] = '\0';
		Append("invalid ");
		Append(whatP);
		Append(": ");
		Append(wordP);
		Append(" (use ");
		AppendLong(low);
		Append(" to ");
		AppendLong(high);
		Append(")");
		TermapyMonitor_Fail(sMessage, TERMAPY_MONITOR_BAD_ARGS);
		return false;
	}
	*valueP = value;
	return true;
}

bool TermapyMonitor_OnOffArg(const char *wordP, const char *whatP, bool *stateP)
{
	if (strcmp(wordP, "on") == 0 || strcmp(wordP, "1") == 0) {
		*stateP = true;
		return true;
	}
	if (strcmp(wordP, "off") == 0 || strcmp(wordP, "0") == 0) {
		*stateP = false;
		return true;
	}
	sMessage[0] = '\0';
	Append("invalid ");
	Append(whatP);
	Append(": ");
	Append(wordP);
	Append(" (use on, off, 1 or 0)");
	TermapyMonitor_Fail(sMessage, TERMAPY_MONITOR_BAD_ARGS);
	return false;
}
