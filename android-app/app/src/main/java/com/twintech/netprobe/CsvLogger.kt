package com.twintech.netprobe

import java.io.BufferedWriter
import java.io.File
import java.io.FileOutputStream
import java.io.OutputStreamWriter

/** Appends one line per row and flushes immediately so a crash loses at most one row. */
class CsvLogger(val file: File) {
    private val writer: BufferedWriter
    // How many rows have been written so far.
    var rows = 0
        private set
    private var closed = false

    // Runs when the logger is created: opens the file and writes the header line if it is new.
    init {
        file.parentFile?.mkdirs()
        val isNew = !file.exists() || file.length() == 0L
        // "true" = append to the end of the file instead of overwriting it.
        writer = BufferedWriter(OutputStreamWriter(FileOutputStream(file, true), Charsets.UTF_8))
        if (isNew) {
            writer.write(SampleRow.HEADER)
            writer.newLine()
            writer.flush()
        }
    }

    // Writes one row. @Synchronized stops two threads writing at the same time and mixing lines.
    @Synchronized
    fun write(row: SampleRow) {
        if (closed) return   // a probe finishing after Stop must not crash the app
        try {
            writer.write(row.toCsv())
            writer.newLine()
            // Save to disk straight away, so data is not lost if the app crashes.
            writer.flush()
            rows++
        } catch (_: java.io.IOException) {
        }
    }

    // Closes the file at the end of the run.
    @Synchronized
    fun close() {
        closed = true
        runCatching { writer.close() }
    }
}
