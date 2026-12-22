"""Defects measured for one exact Git archive partition."""


def archive_selection_errors(commandUnits, missing, unexpected, duplicates,
                             wrongContentOrMode, wrongCommitOrLicense):
    return (max(0, 1 - commandUnits) + max(0, commandUnits - 32767)
            + missing + unexpected + duplicates + wrongContentOrMode + wrongCommitOrLicense)
