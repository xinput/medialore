document.addEventListener("alpine:init", () => {
  Alpine.data("mediaForm", () => ({
    autoFilled: {
      start_date: false,
      end_date: false,
    },
    // Track original values to detect intentionally empty dates
    original: {
      status: null,
      start_date: null,
      end_date: null,
    },

    init() {
      const statusField = this.$el.querySelector('[name="status"]');
      const endDateField = this.$el.querySelector('[name="end_date"]');
      const startDateField = this.$el.querySelector('[name="start_date"]');
      const instanceIdField = this.$el.querySelector('[name="instance_id"]');
      const releaseDate = this.$el.dataset.releaseDate || "";

      // One toggle per date field that offers the shortcut (end_date for
      // "played it, don't remember exactly when" / start_date for "been
      // playing a long-running game since it released") — each is wired
      // the same way, just against a different field and the status value
      // that would otherwise auto-fill "now" into it.
      this.wireReleaseDateToggle({
        fieldName: "end_date",
        field: endDateField,
        statusField,
        releaseDate,
        activeStatus: "Completed",
      });
      this.wireReleaseDateToggle({
        fieldName: "start_date",
        field: startDateField,
        statusField,
        releaseDate,
        activeStatus: "In progress",
      });

      // Check if this is a new form (no instance_id) vs editing existing record
      const isNewForm = !instanceIdField || !instanceIdField.value;

      // Store original values for edit forms
      if (!isNewForm) {
        this.original.status = statusField?.value || null;
        this.original.start_date = startDateField?.value || null;
        this.original.end_date = endDateField?.value || null;
      }
      this.syncOptionalDateField(startDateField);
      this.syncOptionalDateField(endDateField);

      // Initial load handling - only auto-fill for new forms
      // For existing records, respect the saved values (even if empty)
      if (
        isNewForm &&
        statusField &&
        statusField.value === "Completed" &&
        endDateField &&
        !endDateField.value
      ) {
        this.setDateFieldValue(endDateField, this.getCurrentDateTime(endDateField));
        this.autoFilled.end_date = true;
      } else if (
        isNewForm &&
        statusField &&
        statusField.value === "In progress" &&
        startDateField &&
        !startDateField.value
      ) {
        this.setDateFieldValue(
          startDateField,
          this.getCurrentDateTime(startDateField),
        );
        this.autoFilled.start_date = true;
      }

      // Status change handler
      if (statusField) {
        statusField.addEventListener("change", (e) => {
          const status = e.target.value;

          // Clear previously auto-filled fields when status changes
          if (this.autoFilled.start_date && startDateField) {
            this.setDateFieldValue(startDateField, "");
            this.autoFilled.start_date = false;
          }
          if (this.autoFilled.end_date && endDateField) {
            this.setDateFieldValue(endDateField, "");
            this.autoFilled.end_date = false;
          }

          // For edit forms: don't auto-fill if returning to original status
          // where the date was intentionally left empty
          const isReturningToOriginalCompleted =
            status === "Completed" &&
            this.original.status === "Completed" &&
            this.original.end_date === null;

          const isReturningToOriginalInProgress =
            status === "In progress" &&
            this.original.status === "In progress" &&
            this.original.start_date === null;

          // Set new dates based on new status
          if (
            status === "Completed" &&
            endDateField &&
            !endDateField.value &&
            !isReturningToOriginalCompleted
          ) {
            this.setDateFieldValue(
              endDateField,
              this.getCurrentDateTime(endDateField),
            );
            this.autoFilled.end_date = true;
          } else if (
            status === "In progress" &&
            startDateField &&
            !startDateField.value &&
            !isReturningToOriginalInProgress
          ) {
            this.setDateFieldValue(
              startDateField,
              this.getCurrentDateTime(startDateField),
            );
            this.autoFilled.start_date = true;
          }

          this.syncOptionalDateField(startDateField);
          this.syncOptionalDateField(endDateField);
        });
      }
    },

    wireReleaseDateToggle({ fieldName, field, statusField, releaseDate, activeStatus }) {
      const toggle = this.$el.querySelector(
        `[data-release-date-toggle="${fieldName}"]`,
      );
      if (!toggle || !field) {
        return;
      }

      toggle.addEventListener("change", (e) => {
        if (e.target.checked) {
          this.autoFilled[fieldName] = false;
          this.setDateFieldValue(field, this.formatReleaseDate(field, releaseDate));
        } else {
          this.setDateFieldValue(field, "");
          if (statusField && statusField.value === activeStatus) {
            this.setDateFieldValue(field, this.getCurrentDateTime(field));
            this.autoFilled[fieldName] = true;
          }
        }
      });
    },

    setDateFieldValue(field, value) {
      if (!field) {
        return;
      }

      field.value = value;
      this.syncOptionalDateField(field);

      // WebKit can keep stale validity state after scripted datetime changes.
      field.dispatchEvent(new Event("input", { bubbles: true }));
      field.dispatchEvent(new Event("change", { bubbles: true }));
    },

    syncOptionalDateField(field) {
      if (!field) {
        return;
      }

      field.required = false;
      field.removeAttribute("required");
      field.setCustomValidity("");

      const value = field.value;
      field.defaultValue = "";
      field.value = value;
    },

    formatReleaseDate(field, releaseDate) {
      if (!releaseDate) {
        return "";
      }

      if (field.type === "datetime-local") {
        return `${releaseDate}T00:00`;
      }

      return releaseDate;
    },

    getCurrentDateTime(field) {
      const date = new Date();

      if (field.type === "datetime-local") {
        return new Date(date.getTime() - date.getTimezoneOffset() * 60000)
          .toISOString()
          .slice(0, 16);
      } else if (field.type === "date") {
        return date.toISOString().slice(0, 10);
      }

      // Fallback to date format
      return date.toISOString().slice(0, 10);
    },
  }));
});
